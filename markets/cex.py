"""CEX spot gaps, read-only. Public tickers only (no keys, no orders, no wallets).

Gap = buy at the ask on exchange A, sell at the bid on exchange B.
net % = (bidB/askA - 1) - takerA - takerB - withdrawal fee (as % of the crypto bank)."""
from __future__ import annotations

import asyncio
import time

import config
from models import Deal

EXCHANGES = ("Binance", "Bybit", "OKX", "KuCoin", "Gate", "MEXC")

# Typical withdrawal fee in coin units (ESTIMATES, cheapest common network). Unknown coins use $1.
WITHDRAW_FEE_EST = {
    "BTC": 0.0002, "ETH": 0.0015, "BNB": 0.0005, "SOL": 0.008, "XRP": 0.2, "DOGE": 4, "ADA": 1, "TRX": 1,
    "TON": 0.05, "AVAX": 0.01, "LINK": 0.3, "DOT": 0.1, "LTC": 0.001, "BCH": 0.001, "SUI": 0.1, "NEAR": 0.1,
    "APT": 0.01, "ARB": 0.5, "OP": 0.3, "PEPE": 600000, "SHIB": 300000, "UNI": 0.3, "ATOM": 0.01, "XLM": 0.02,
    "FIL": 0.01, "ETC": 0.01, "HBAR": 1, "TAO": 0.001, "WLD": 0.5, "ENA": 2, "FET": 2, "INJ": 0.03,
    "SEI": 0.1, "TIA": 0.1, "ICP": 0.01, "AAVE": 0.02, "XMR": 0.0001, "TRUMP": 0.05, "WIF": 0.1, "BONK": 50000,
}
MIN_QUOTE_VOL = 100_000      # USDT 24h on each leg
MAX_TRADE_AGE_S = 15 * 60
MAX_GROSS = 0.30             # gaps above 30% are almost always a different token sharing a ticker / halted chain


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


# ---------- parsers: return {BASE: {bid, ask, bid_sz, ask_sz, qvol}} (sizes in base units, None = unknown)
def parse_binance(rows):
    out = {}
    for r in rows:
        s = r.get("symbol", "")
        if s.endswith("USDT") and _f(r.get("askPrice")) > 0 and _f(r.get("bidPrice")) > 0:
            out[s[:-4]] = dict(bid=_f(r["bidPrice"]), ask=_f(r["askPrice"]), bid_sz=_f(r.get("bidQty")),
                               ask_sz=_f(r.get("askQty")), qvol=_f(r.get("quoteVolume")))
    return out


parse_mexc = parse_binance


def parse_bybit(d):
    out = {}
    for r in ((d.get("result") or {}).get("list") or []):
        s = r.get("symbol", "")
        if s.endswith("USDT") and _f(r.get("ask1Price")) > 0:
            out[s[:-4]] = dict(bid=_f(r.get("bid1Price")), ask=_f(r["ask1Price"]), bid_sz=_f(r.get("bid1Size")),
                               ask_sz=_f(r.get("ask1Size")), qvol=_f(r.get("turnover24h")))
    return out


def parse_okx(d):
    out = {}
    for r in d.get("data") or []:
        i = r.get("instId", "")
        if i.endswith("-USDT") and _f(r.get("askPx")) > 0:
            out[i[:-5]] = dict(bid=_f(r.get("bidPx")), ask=_f(r["askPx"]), bid_sz=_f(r.get("bidSz")),
                               ask_sz=_f(r.get("askSz")), qvol=_f(r.get("volCcy24h")))
    return out


def parse_kucoin(d):
    out = {}
    for r in ((d.get("data") or {}).get("ticker") or []):
        s = r.get("symbol", "")
        if s.endswith("-USDT") and _f(r.get("sell")) > 0:
            out[s[:-5]] = dict(bid=_f(r.get("buy")), ask=_f(r["sell"]), bid_sz=_f(r.get("bestBidSize")),
                               ask_sz=_f(r.get("bestAskSize")), qvol=_f(r.get("volValue")))
    return out


def parse_gate(rows):
    out = {}
    for r in rows:
        s = r.get("currency_pair", "")
        if s.endswith("_USDT") and _f(r.get("lowest_ask")) > 0:
            out[s[:-5]] = dict(bid=_f(r.get("highest_bid")), ask=_f(r["lowest_ask"]),
                               bid_sz=_f(r.get("highest_size")) or None, ask_sz=_f(r.get("lowest_size")) or None,
                               qvol=_f(r.get("quote_volume")))
    return out


TICKERS = {
    "Binance": (["https://data-api.binance.vision/api/v3/ticker/24hr", "https://api.binance.com/api/v3/ticker/24hr"],
                parse_binance),
    "Bybit": (["https://api.bybit.com/v5/market/tickers?category=spot"], parse_bybit),
    "OKX": (["https://www.okx.com/api/v5/market/tickers?instType=SPOT"], parse_okx),
    "KuCoin": (["https://api.kucoin.com/api/v1/market/allTickers"], parse_kucoin),
    "Gate": (["https://api.gateio.ws/api/v4/spot/tickers"], parse_gate),
    "MEXC": (["https://api.mexc.com/api/v3/ticker/24hr"], parse_mexc),
}


def last_trade_url(ex, base):
    return {
        "Binance": f"https://data-api.binance.vision/api/v3/trades?symbol={base}USDT&limit=1",
        "Bybit": f"https://api.bybit.com/v5/market/recent-trade?category=spot&symbol={base}USDT&limit=1",
        "OKX": f"https://www.okx.com/api/v5/market/trades?instId={base}-USDT&limit=1",
        "KuCoin": f"https://api.kucoin.com/api/v1/market/histories?symbol={base}-USDT",
        "Gate": f"https://api.gateio.ws/api/v4/spot/trades?currency_pair={base}_USDT&limit=1",
        "MEXC": f"https://api.mexc.com/api/v3/trades?symbol={base}USDT&limit=1",
    }[ex]


def parse_last_trade_ms(ex, d) -> float | None:
    try:
        if ex in ("Binance", "MEXC"):
            return float(d[0]["time"])
        if ex == "Bybit":
            return float(d["result"]["list"][0]["time"])
        if ex == "OKX":
            return float(d["data"][0]["ts"])
        if ex == "KuCoin":
            return float(d["data"][-1]["time"]) / 1e6
        if ex == "Gate":
            return float(d[0]["create_time_ms"])
    except (KeyError, IndexError, TypeError, ValueError):
        return None
    return None


def gate_book_url(base):
    return f"https://api.gateio.ws/api/v4/spot/order_book?currency_pair={base}_USDT&limit=1"


def parse_status(ex, d):
    """(deposit_ok, withdraw_ok, withdraw_fee_coin|None) from the keyless currency endpoints, or None."""
    try:
        if ex == "KuCoin":
            ch = d["data"]["chains"]
            fees = [_f(c.get("withdrawalMinFee")) for c in ch if c.get("isWithdrawEnabled")]
            return (any(c.get("isDepositEnabled") for c in ch), any(c.get("isWithdrawEnabled") for c in ch),
                    min(fees) if fees else None)
        if ex == "Gate":
            return (not d.get("deposit_disabled"), not (d.get("withdraw_disabled") or d.get("withdraw_delayed")),
                    None)
    except (KeyError, TypeError):
        return None
    return None


STATUS_URL = {"KuCoin": "https://api.kucoin.com/api/v3/currencies/{c}",
              "Gate": "https://api.gateio.ws/api/v4/spot/currencies/{c}"}


def universe(books: dict, n: int = 40) -> list[str]:
    ref = books.get("Binance") or max(books.values(), key=len, default={})
    ranked = sorted(ref.items(), key=lambda kv: -kv[1]["qvol"])
    return [b for b, _ in ranked if b not in ("USDC", "FDUSD", "TUSD", "DAI", "USDE", "BUSD", "EUR", "USD1")][:n]


def candidates(books: dict, coins: list[str], bank_usd: float) -> list[dict]:
    """Gross gaps before trade-recency/status checks. Depth None (unknown) is checked later."""
    out = []
    for c in coins:
        quotes = {ex: q[c] for ex, q in books.items() if c in q}
        for a, qa in quotes.items():
            for b, qb in quotes.items():
                if a == b or qa["ask"] <= 0 or qb["bid"] <= 0:
                    continue
                gross = qb["bid"] / qa["ask"] - 1
                if gross <= 0 or gross > MAX_GROSS:
                    continue
                if qa["qvol"] < MIN_QUOTE_VOL or qb["qvol"] < MIN_QUOTE_VOL:
                    continue
                fee_pct = config.fee_for(a) + config.fee_for(b)
                wfee_coin = WITHDRAW_FEE_EST.get(c)
                wfee_usd = wfee_coin * qa["ask"] if wfee_coin is not None else 1.0
                net = gross * 100 - fee_pct - wfee_usd / bank_usd * 100
                out.append(dict(coin=c, buy=a, sell=b, ask=qa["ask"], bid=qb["bid"], ask_sz=qa["ask_sz"],
                                bid_sz=qb["bid_sz"], gross=gross * 100, fee_pct=fee_pct, wfee_usd=wfee_usd,
                                wfee_est=True, net=net))
    out.sort(key=lambda x: -x["net"])
    return out


def to_deal(c: dict, bank_usd: float) -> Deal:
    qty = bank_usd / c["ask"]
    profit = bank_usd * c["net"] / 100
    return Deal(kind="cex", key=f"cex|{c['coin']}|{c['buy']}|{c['sell']}", margin=c["net"],
                title=f"{c['coin']}/USDT: buy {c['buy']}, sell {c['sell']}",
                data=dict(c, qty=qty, profit_usd=profit, bank_usd=bank_usd))


async def scan(http, bank_usd: float, min_margin: float, status: dict, max_checks: int = 8, progress=None,
               relay=None) -> list[Deal]:
    books = {}

    async def load(ex):
        if progress:
            progress.start(ex)
        urls, parser = TICKERS[ex]
        err = None
        for u in urls:
            try:
                books[ex] = parser(await http.get(u))
                status[ex] = {"ok": True, "status": f"{len(books[ex])} USDT pairs", "at": time.time()}
                if progress:
                    progress.done(ex, "ok", len(books[ex]), "pairs")
                return
            except Exception as e:  # noqa: BLE001
                err = e
        got = relay.http(ex) if relay is not None else None
        if got:
            rh, age = got
            for u in urls:
                try:
                    books[ex] = parser(await rh.get(u))
                except Exception:  # noqa: BLE001
                    continue
                from relay import age_text
                status[ex] = {"ok": True, "status": f"{len(books[ex])} USDT pairs · via relay, {age_text(age)}",
                              "at": time.time(), "relay_age": age}
                if progress:
                    progress.done(ex, "ok", len(books[ex]), f"pairs · via relay, {age_text(age)}")
                return
        status[ex] = {"ok": False, "status": f"blocked/failed: {type(err).__name__} {str(err)[:60]}",
                      "at": time.time()}
        if progress:
            progress.done(ex, "blocked", note=str(err)[:30])

    await asyncio.gather(*(load(ex) for ex in EXCHANGES))
    if len(books) < 2:
        return []
    coins = universe(books)
    cands = [c for c in candidates(books, coins, bank_usd) if c["net"] >= min_margin]
    deals = []
    for c in cands[:max_checks]:
        ok = await verify(http, c, bank_usd)
        if ok and c["net"] >= min_margin:
            deals.append(to_deal(c, bank_usd))
    return deals


async def verify(http, c: dict, bank_usd: float) -> bool:
    """Recent trades on both legs, top-of-book depth >= bank, keyless deposit/withdraw status where public."""
    now_ms = time.time() * 1000
    for ex in (c["buy"], c["sell"]):
        try:
            t = parse_last_trade_ms(ex, await http.get(last_trade_url(ex, c["coin"])))
        except Exception:  # noqa: BLE001
            t = None
        if t is None or now_ms - t > MAX_TRADE_AGE_S * 1000:
            return False
    for side, ex, key in (("ask", c["buy"], "ask_sz"), ("bid", c["sell"], "bid_sz")):
        if c[key] is None and ex == "Gate":
            try:
                ob = await http.get(gate_book_url(c["coin"]))
                lvl = (ob["asks"] if side == "ask" else ob["bids"])[0]
                c[key] = _f(lvl[1])
            except Exception:  # noqa: BLE001
                return False
    if (c["ask_sz"] or 0) * c["ask"] < bank_usd or (c["bid_sz"] or 0) * c["bid"] < bank_usd:
        return False
    c["status"] = {}
    for role, ex in (("withdraw", c["buy"]), ("deposit", c["sell"])):
        if ex in STATUS_URL:
            try:
                st = parse_status(ex, await http.get(STATUS_URL[ex].format(c=c["coin"])))
            except Exception:  # noqa: BLE001
                st = None
            if st is None:
                c["status"][ex] = "unverified"
                continue
            dep, wd, fee = st
            ok = wd if role == "withdraw" else dep
            c["status"][ex] = f"{role} {'open' if ok else 'SUSPENDED'}"
            if not ok:
                return False
            if role == "withdraw" and fee is not None:
                c["wfee_usd"], c["wfee_est"] = fee * c["ask"], False
                c["net"] = c["gross"] - c["fee_pct"] - c["wfee_usd"] / bank_usd * 100
        else:
            c["status"][ex] = f"{role} status unverified"
    return True
