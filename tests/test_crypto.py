import pytest

from conftest import load
from markets import cex, nft, p2p


def test_cex_parsers():
    for parse, f in ((cex.parse_binance, "binance_24hr.json"), (cex.parse_mexc, "mexc_24hr.json"),
                     (cex.parse_okx, "okx_tickers.json"), (cex.parse_kucoin, "kucoin_tickers.json"),
                     (cex.parse_gate, "gate_tickers.json")):
        q = parse(load(f))
        assert "BTC" in q and q["BTC"]["ask"] >= q["BTC"]["bid"] > 0 and q["BTC"]["qvol"] > 0, f


def test_cex_last_trade_and_status():
    for ex, f in (("Binance", "binance_tr.json"), ("OKX", "okx_tr.json"), ("KuCoin", "kucoin_tr.json"),
                  ("Gate", "gate_tr.json"), ("MEXC", "mexc_tr.json")):
        assert cex.parse_last_trade_ms(ex, load(f)) > 1.7e12, ex
    assert cex.parse_status("KuCoin", load("kucoin_currency_sol.json"))[:2] == (True, True)
    assert cex.parse_status("Gate", load("gate_currency_sol.json"))[:2] == (True, True)


def test_cex_candidates_net_of_fees_and_withdrawal():
    books = {"A": {"SOL": dict(bid=99.9, ask=100.0, bid_sz=100, ask_sz=100, qvol=1e7)},
             "B": {"SOL": dict(bid=102.0, ask=102.1, bid_sz=100, ask_sz=100, qvol=1e7)}}
    c = cex.candidates(books, ["SOL"], 50)
    best = c[0]
    assert (best["buy"], best["sell"]) == ("A", "B")
    # gross 2% - 0.2% fees - 0.008 SOL * $100 / $50 = 1.6%  => 0.2%
    assert best["net"] == pytest.approx(2.0 - 0.2 - 1.6, abs=1e-6)


def test_cex_skips_ticker_collisions_and_thin_volume():
    books = {"A": {"X": dict(bid=1, ask=1, bid_sz=1e6, ask_sz=1e6, qvol=1e7)},
             "B": {"X": dict(bid=2, ask=2.1, bid_sz=1e6, ask_sz=1e6, qvol=1e7)},
             "C": {"X": dict(bid=1.05, ask=1.06, bid_sz=1e6, ask_sz=1e6, qvol=10)}}
    assert cex.candidates(books, ["X"], 50) == []


def test_p2p_parse_and_filters():
    buy = p2p.parse_bybit(load("bybit_p2p_buy.json"), "buy")
    sell = p2p.parse_bybit(load("bybit_p2p_sell.json"), "sell")
    assert buy and sell and buy[0]["price"] > 1000
    assert p2p.parse_binance(load("binance_p2p_ngn_empty.json"), "buy") == []
    q = p2p.qualified(buy, 70000)
    assert all(a["rate"] >= 95 and a["orders"] >= 100 and a["min"] <= 70000 <= a["max"] for a in q)


def test_p2p_spread_math():
    mk = lambda side, price: dict(platform="Bybit", side=side, price=price, min=1000, max=500000, orders=500,
                                  rate=99, name="m", url="u")
    sp = p2p.best_spread([mk("buy", 1500), mk("buy", 1490)], [mk("sell", 1520), mk("sell", 1530)], 70000, fee_pct=0)
    assert sp["buy"]["price"] == 1490 and sp["sell"]["price"] == 1530
    assert sp["net"] == pytest.approx((1530 / 1490 - 1) * 100)
    assert p2p.best_spread([mk("buy", 1500)], [dict(mk("sell", 1600), rate=80)], 70000) is None


def test_nft_expired_and_unfunded_pools_ignored():
    pools = load("magiceden_pools_mad_lads.json")
    stats = load("magiceden_stats_mad_lads.json")
    r = nft.evaluate("mad_lads", stats, pools, now=1797057000)
    # the 87 SOL "bid" in the sample is an expired pool from 2024 and must not count
    assert r is None or r["bid"] < 87
    p = {"spotPrice": 5e9, "poolType": "buy_sided", "buyOrdersAmount": 1, "buysidePaymentAmount": 5e9,
         "expiry": 0, "curveType": "exp", "curveDelta": 0, "lpFeeBp": 0}
    assert nft.pool_bid(p, now=1) == 5.0
    assert nft.pool_bid(dict(p, buysidePaymentAmount=1e9), now=1) is None
    assert nft.pool_bid(dict(p, expiry=10), now=100) is None
