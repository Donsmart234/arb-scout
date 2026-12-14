"""BetKing, Nairabet, BangBet, 22Bet, Melbet, Parimatch: parsers, start times, relay freshness and status."""
import asyncio
import copy
import time
from datetime import datetime, timezone

import pytest

import relay
from books import bangbet, betking, nairabet, onexbet
from books.parimatch import Parimatch
from conftest import load
from net import Blocked
from scanner import Scanner

UTC = timezone.utc


# ---------------- parse_start (shared by Nairabet and BetKing)
@pytest.mark.parametrize("raw, want", [
    ("Mon 2026-12-14 9:00 PM WAT (UTC+01:00)", datetime(2026, 12, 14, 20, 0, tzinfo=UTC)),
    ("Sun 2026-12-13 12:30 AM WAT (UTC+01:00)", datetime(2026, 12, 12, 23, 30, tzinfo=UTC)),
    ("Sat 2026-12-12 3:00 PM GMT (UTC+00:00)", datetime(2026, 12, 12, 15, 0, tzinfo=UTC)),
    ("2026-12-14T20:00:00Z", datetime(2026, 12, 14, 20, 0, tzinfo=UTC)),
    ("2026-12-14T21:00:00+01:00", datetime(2026, 12, 14, 20, 0, tzinfo=UTC)),
    ("2026-12-14T20:00:00", datetime(2026, 12, 14, 20, 0, tzinfo=UTC)),          # no zone = UTC
    ("2026-12-14 20:00:00", datetime(2026, 12, 14, 20, 0, tzinfo=UTC)),
    ("2026-12-14T20:00:00.000Z", datetime(2026, 12, 14, 20, 0, tzinfo=UTC)),
    (1797278400000, datetime(2026, 12, 14, 20, 0, tzinfo=UTC)),                 # epoch ms
    ("1797278400000", datetime(2026, 12, 14, 20, 0, tzinfo=UTC)),
    (1797278400, datetime(2026, 12, 14, 20, 0, tzinfo=UTC)),                    # epoch s
])
def test_parse_start_forms(raw, want):
    got = nairabet.parse_start(raw)
    assert got == want and got.tzinfo is not None


@pytest.mark.parametrize("raw", [None, "", "soon", "2026-13-45T99:00:00", True, "Mon 9 PM"])
def test_parse_start_rejects_junk(raw):
    assert nairabet.parse_start(raw) is None


# ---------------- Nairabet
def test_nairabet_fixture_text_dates():
    recs = nairabet.parse("football", load("nairabet_football.json"))
    assert recs and {r.market for r in recs} <= {"1X2", "OU", "BTTS"}
    assert all(r.book == "Nairabet" and r.currency == "NGN" for r in recs)
    assert all(r.line == "2.5" for r in recs if r.market == "OU")


def test_nairabet_iso_dates_same_result():
    """The live feed sends ISO "...Z" start dates to some clients (seen 2026-12-14): same records either way."""
    d = load("nairabet_football.json")
    iso = copy.deepcopy(d)
    for ev in iso["events"]:
        ev["startDate"] = nairabet.parse_start(ev["startDate"]).strftime("%Y-%m-%dT%H:%M:%SZ")
    a, b = nairabet.parse("football", d), nairabet.parse("football", iso)
    assert len(a) == len(b) > 0
    assert [(r.home, r.away, r.start_utc, r.outcome, r.odds) for r in a] == \
        [(r.home, r.away, r.start_utc, r.outcome, r.odds) for r in b]


def test_nairabet_enhanced_prices_carry_note():
    recs = nairabet.parse("football", load("nairabet_football.json"))
    assert any("Enhanced" in r.note for r in recs) or all(not r.note for r in recs)


# ---------------- BetKing
def test_betking_fixture():
    recs = betking.parse(load("betking_popular_2025.json"))
    assert recs and all(r.book == "BetKing" and r.sport == "football" for r in recs)
    assert {r.market for r in recs} <= {"1X2", "OU", "BTTS"}


def test_betking_iso_item_date_uses_parse_start():
    item = {"ItemName": "Chelsea - Arsenal", "ItemDate": "2026-12-14T20:00:00", "TournamentName": "EPL",
            "OddsCollection": [{"OddsType": {"OddsTypeName": "1X2"}, "SpecialBetValue": 0,
                                "MatchOdds": [{"OddAttribute": {"OddName": "1"}, "Outcome": {"OddOutcome": 2.4}},
                                              {"OddAttribute": {"OddName": "X"}, "Outcome": {"OddOutcome": 3.3}},
                                              {"OddAttribute": {"OddName": "2"}, "Outcome": {"OddOutcome": 2.9}}]}]}
    recs = betking.parse({"AreaMatches": [{"SportID": 1, "Items": [item]}]})
    assert len(recs) == 3
    start = recs[0].start_utc
    assert start == datetime(2026, 12, 14, 20, 0, tzinfo=UTC)
    item["ItemDate"] = "Mon 2026-12-14 9:00 PM WAT (UTC+01:00)"
    assert betking.parse({"AreaMatches": [{"SportID": 1, "Items": [item]}]})[0].start_utc == start


# ---------------- BangBet, 22Bet, Melbet, Parimatch
def test_bangbet_fixtures():
    for g in (0, 3, 5):
        recs = bangbet.parse("football", load(f"bangbet_football_g{g}.json"))
        assert recs and all(r.book == "BangBet" for r in recs)


def test_onex_family_fixtures():
    a = onexbet.parse("football", load("onex22_football.json"), "https://22bet.com", book="22Bet")
    b = onexbet.parse("football", load("melbet_football.json"), "https://melbet.com", book="Melbet")
    assert a and b and {r.book for r in a} == {"22Bet"} and {r.book for r in b} == {"Melbet"}


def test_parimatch_report_only():
    with pytest.raises(Blocked, match="closed"):
        asyncio.run(Parimatch().fetch(None))


# ---------------- relay freshness + status
NEW = ("BetKing", "BangBet", "Nairabet", "22Bet", "Melbet")


def test_new_books_in_relay_sources_with_20_min_rule():
    for n in NEW:
        assert n in relay.SOURCES and n in relay.ODDS_SOURCES
        assert relay.RelayCache.max_age(n) == 20 * 60
    assert relay.SOURCES[:4] == ("Stake", "SportyBet", "Binance", "Bybit P2P")


def test_relay_older_than_20_min_never_used():
    c = relay.RelayCache()
    now = time.time()
    assert c.put("BetKing", now - 21 * 60, [{"k": "x", "r": {}}])
    assert c.http("BetKing", now) is None          # too old: refused
    assert c.put("Nairabet", now - 5 * 60, [{"k": "x", "r": {}}])
    assert c.http("Nairabet", now) is not None


class BlockedHttp:
    replay = False

    async def get(self, *a, **k):
        raise Blocked("challenge page")

    async def post(self, *a, **k):
        raise Blocked("challenge page")


def test_betking_blocked_shows_phone_relay_status():
    sc = Scanner()
    b = sc.book("BetKing")
    asyncio.run(sc._run_book(b, BlockedHttp()))
    assert b.ok is False and b.status == "Nigeria only: turn on phone relay"
    assert sc.book_status()["BetKing"]["status"] == "blocked"


def test_betking_stale_relay_marked_stale_not_live():
    sc = Scanner()
    b = sc.book("BetKing")
    sc.relay.put("BetKing", time.time() - 45 * 60, [{"k": "x", "r": {}}])
    asyncio.run(sc._run_book(b, BlockedHttp()))
    assert b.ok is False and "too stale" in b.status
    st = sc.book_status()["BetKing"]
    assert st["status"] == "stale" and st["events"] == 0


def test_book_status_ok_counts():
    sc = Scanner()
    b = sc.book("Nairabet")
    d = load("nairabet_football.json")

    class FixHttp:
        async def get(self, url, **k):
            if "sportId=66" in url:
                return d
            return {"events": []}

    asyncio.run(sc._run_book(b, FixHttp()))
    st = sc.book_status()["Nairabet"]
    assert st["status"] == "ok" and st["events"] > 0 and st["prices"] > 0
    assert sc.book_status()["Stake"]["status"] == "not scanned"
