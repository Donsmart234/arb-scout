from datetime import datetime, timezone

import pytest

from books import betway, msport, onexbet, sportybet, stake
from conftest import load
from net import Blocked

NOW = datetime(2026, 12, 12, 6, 30, tzinfo=timezone.utc)


def test_sportybet_listing_and_truncation():
    d = load("sportybet_mma_listing.json")
    recs = sportybet.parse("mma", d)
    assert recs and all(r.market == "WIN2" and r.event_key.startswith("sr:match:") for r in recs)
    assert "sr:tournament:53808" in sportybet.truncated_tournaments(d)
    assert recs[0].url.startswith("https://www.sportybet.com/ng/sport/mma/") and recs[0].url.endswith(recs[0].event_key)


def test_sportybet_pcevents_full_tournament():
    recs = sportybet.parse_events("mma", load("sportybet_pcevents_ufc335.json"))
    per = {(r.home, r.outcome): r.odds for r in recs}
    assert per[("Pereira, Alex", "1")] == 2.48 and per[("Pereira, Alex", "2")] == 1.57


def test_sportybet_rate_limit_is_blocked():
    with pytest.raises(Blocked):
        sportybet.parse("football", load("sportybet_ratelimited.json"))


def test_stake_boosts_match_known_values():
    recs = stake.parse("mma", load("stake_mma_ufc335.json"), factor=1.5, max_usd=30, now=NOW)
    boosted = {(r.home, r.outcome): r for r in recs if r.boosted}
    # validated against Stake's UI on 2026-12-12: 3.72 / 2.35 / 2.49 / 3.44 (we floor: 3.43, conservative)
    assert boosted[("Alex Pereira", "1")].odds == 3.72 and boosted[("Alex Pereira", "1")].orig_odds == 2.48
    assert boosted[("Alex Pereira", "2")].odds == 2.35
    assert boosted[("Charles Oliveira", "1")].odds == 2.49
    assert boosted[("Charles Oliveira", "2")].odds in (3.43, 3.44)
    b = boosted[("Alex Pereira", "1")]
    assert b.currency == "USD" and b.boost_max_stake == 30 and b.event_key == "sr:match:77426592"
    assert "confirm" in b.note
    assert all(r.market == "WIN2" for r in recs)          # MMA rounds totals are skipped
    assert b.url == "https://stake.com/sports/mma/ufc/ufc-335-oliveira-vs-lopes/" + "1797130800000-alex-pereira-sergei-pavlovich"


def test_stake_ambiguous_boost_on_3way_marked_possible():
    recs = stake.parse("football", load("stake_soccer_mancity.json"), now=NOW)
    b = [r for r in recs if r.boosted and r.market == "1X2"]
    assert len(b) == 3 and all("not which side" in r.note for r in b)


def test_msport_football():
    recs = msport.parse("football", load("msport_football.json"))
    mk = {r.market for r in recs}
    assert "1X2" in mk and all(r.line == "2.5" for r in recs if r.market == "OU")
    assert all(r.event_key.startswith("sr:match:") for r in recs)


def test_betway_football_uses_betradar_ids():
    recs = betway.parse("football", "1X2", load("betway_football.json"))
    assert recs and {r.outcome for r in recs} <= {"1", "X", "2"}
    assert all(r.event_key.startswith("sr:match:") for r in recs)


def test_onexbet_parser_synthetic():
    # SYNTHETIC sample (1xBet is blocked from the sandbox); layout per the public LineFeed format.
    d = {"Value": [{"I": 1, "O1": "Alex Pereira", "O2": "Sergei Pavlovich", "S": 1797130800, "L": "UFC 335",
                    "LI": 9, "E": [{"G": 1, "T": 1, "C": 2.5}, {"G": 1, "T": 3, "C": 1.6}]},
                   {"I": 2, "O1": "Chelsea", "O2": "Arsenal", "S": 1797130800, "L": "EPL", "LI": 1,
                    "E": [{"G": 1, "T": 1, "C": 2.9}, {"G": 1, "T": 2, "C": 3.4}, {"G": 1, "T": 3, "C": 2.5},
                          {"G": 17, "T": 9, "C": 1.9, "P": 2.5}, {"G": 17, "T": 10, "C": 1.95, "P": 2.5},
                          {"G": 17, "T": 9, "C": 1.3, "P": 1.5}]}]}
    mma = onexbet.parse("mma", {"Value": d["Value"][:1]})
    assert {(r.market, r.outcome) for r in mma} == {("WIN2", "1"), ("WIN2", "2")}
    fb = onexbet.parse("football", {"Value": d["Value"][1:]})
    assert {(r.market, r.outcome) for r in fb} == {("1X2", "1"), ("1X2", "X"), ("1X2", "2"), ("OU", "O"), ("OU", "U")}
