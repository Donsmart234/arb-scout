"""Naira P2P spread, read-only. Bybit P2P (public listing) and Binance P2P (public search).
Binance P2P stopped NGN in 2024; its search returns no NGN ads, which /books reports as 'no NGN ads'.

buy USDT at the cheapest qualified seller ad, sell USDT at the richest qualified buyer ad (same or other
platform). Qualified = completion >= 95 %, >= 100 orders, and the ad's naira limits fit the bank."""
from __future__ import annotations

import time

import config
from models import Deal

BYBIT = "https://api2.bybit.com/fiat/otc/item/online"
BINANCE = "https://p2p.binance.com/bapi/c2c/v2/friendly/c2c/adv/search"
MIN_RATE, MIN_ORDERS = 95.0, 100


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def parse_bybit(d, side: str):
    """side 'buy' = ads where you BUY USDT (Bybit side=1), 'sell' = ads where you SELL USDT (side=0)."""
    out = []
    for it in ((d.get("result") or {}).get("items") or []):
        out.append(dict(platform="Bybit", side=side, price=_f(it.get("price")), min=_f(it.get("minAmount")),
                        max=_f(it.get("maxAmount")), orders=int(it.get("recentOrderNum") or 0),
                        rate=_f(it.get("recentExecuteRate")), name=it.get("nickName", "?"),
                        url="https://www.bybit.com/fiat/trade/otc/?actionType=%d&token=USDT&fiat=NGN"
                            % (1 if side == "buy" else 0)))
    return out


def parse_binance(d, side: str):
    out = []
    for row in d.get("data") or []:
        adv, ad = row.get("adv") or {}, row.get("advertiser") or {}
        out.append(dict(platform="Binance", side=side, price=_f(adv.get("price")),
                        min=_f(adv.get("minSingleTransAmount")), max=_f(adv.get("maxSingleTransAmount")),
                        orders=int(ad.get("monthOrderCount") or 0), rate=_f(ad.get("monthFinishRate")) * 100,
                        name=ad.get("nickName", "?"),
                        url="https://p2p.binance.com/en/trade/%s/USDT?fiat=NGN" % ("buy" if side == "buy" else "sell")))
    return out


def qualified(ads, bank_ngn):
    return [a for a in ads if a["price"] > 0 and a["rate"] >= MIN_RATE and a["orders"] >= MIN_ORDERS
            and a["min"] <= bank_ngn <= a["max"] * 1.0001]


def best_spread(buy_ads, sell_ads, bank_ngn, fee_pct=None):
    fee = config.P2P_FEE if fee_pct is None else fee_pct
    b, s = qualified(buy_ads, bank_ngn), qualified(sell_ads, bank_ngn)
    if not b or not s:
        return None
    lo = min(b, key=lambda a: a["price"])
    # sell leg: naira received = usdt * price must fit the buyer ad's limits too
    usdt = bank_ngn / lo["price"] * (1 - fee / 100)
    s2 = [a for a in s if a["min"] <= usdt * a["price"] <= a["max"] * 1.0001] or s
    hi = max(s2, key=lambda a: a["price"])
    proceeds = usdt * hi["price"] * (1 - fee / 100)
    net = (proceeds / bank_ngn - 1) * 100
    return dict(buy=lo, sell=hi, usdt=usdt, proceeds=proceeds, profit=proceeds - bank_ngn, net=net,
                gross=(hi["price"] / lo["price"] - 1) * 100)


def to_deal(sp, bank_ngn) -> Deal:
    return Deal(kind="p2p", key=f"p2p|{sp['buy']['platform']}|{sp['sell']['platform']}", margin=sp["net"],
                title=f"USDT/NGN P2P: buy on {sp['buy']['platform']}, sell on {sp['sell']['platform']}",
                data=dict(sp, bank_ngn=bank_ngn))


def bybit_body(code: str, bank_ngn) -> dict:
    return {"tokenId": "USDT", "currencyId": "NGN", "payment": [], "side": code, "size": "50", "page": "1",
            "amount": str(int(bank_ngn)) if bank_ngn else ""}


async def fetch_bybit(http, bank_ngn) -> dict:
    ads = {"buy": [], "sell": []}
    for side, code in (("buy", "1"), ("sell", "0")):
        ads[side] += parse_bybit(await http.post(BYBIT, bybit_body(code, bank_ngn)), side)
    return ads


async def scan(http, bank_ngn, min_margin, status, progress=None, relay=None) -> list[Deal]:
    ads = {"buy": [], "sell": []}
    if progress:
        progress.start("Bybit P2P")
    try:
        try:
            got, via = await fetch_bybit(http, bank_ngn), ""
        except Exception:
            rel = relay.http("Bybit P2P") if relay is not None else None
            if not rel:
                raise
            from relay import age_text
            got, via = await fetch_bybit(rel[0], bank_ngn), f" · via relay, {age_text(rel[1])}"
        ads["buy"] += got["buy"]
        ads["sell"] += got["sell"]
        status["Bybit P2P"] = {"ok": True, "status": f"{len(ads['buy'])} buy / {len(ads['sell'])} sell ads{via}",
                               "at": time.time()}
        if progress:
            progress.done("Bybit P2P", "ok", len(ads["buy"]) + len(ads["sell"]), "ads" + via)
    except Exception as e:  # noqa: BLE001
        status["Bybit P2P"] = {"ok": False, "status": f"failed: {type(e).__name__} {str(e)[:50]}", "at": time.time()}
        if progress:
            progress.done("Bybit P2P", "blocked", note=str(e)[:30] or type(e).__name__)
    if progress:
        progress.start("Binance P2P")
    try:
        n = 0
        for side, tt in (("buy", "BUY"), ("sell", "SELL")):
            d = await http.post(BINANCE, {"fiat": "NGN", "page": 1, "rows": 20, "tradeType": tt, "asset": "USDT",
                                          "transAmount": int(bank_ngn)})
            got = parse_binance(d, side)
            ads[side] += got
            n += len(got)
        status["Binance P2P"] = {"ok": n > 0, "status": f"{n} ads" if n else "no NGN ads (Binance paused NGN P2P)",
                                 "at": time.time()}
        if progress:
            progress.done("Binance P2P", "ok" if n else "nodata", n, "ads", "" if n else "no NGN ads")
    except Exception as e:  # noqa: BLE001
        status["Binance P2P"] = {"ok": False, "status": f"failed: {type(e).__name__}", "at": time.time()}
        if progress:
            progress.done("Binance P2P", "blocked", note=type(e).__name__)
    sp = best_spread(ads["buy"], ads["sell"], bank_ngn)
    if sp and sp["net"] >= min_margin:
        return [to_deal(sp, bank_ngn)]
    if sp:
        status["P2P spread"] = {"ok": True, "status": f"best net {sp['net']:+.2f}% (below {min_margin}%)",
                                "at": time.time()}
    return []
