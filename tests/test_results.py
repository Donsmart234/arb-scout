from datetime import datetime, timezone

import results
from miniapp import settle_bet


def _bet(sport, home, away, legs, start="2026-12-05T12:30:00+00:00"):
    return {"status": "open", "sport": sport, "home": home, "away": away, "start": start, "total_ngn": 10000,
            "legs": [dict(market=m, outcome=o, line=ln, payout_ngn=p) for m, o, ln, p in legs]}


SOCCER = {"events": [{"date": "2026-12-05T12:30Z", "competitions": [{"date": "2026-12-05T12:30Z",
          "status": {"type": {"completed": True, "name": "STATUS_FULL_TIME"}}, "competitors": [
              {"homeAway": "home", "score": "3", "winner": True, "team": {"displayName": "Chelsea"}},
              {"homeAway": "away", "score": "0", "winner": False, "team": {"displayName": "Liverpool"}}]}]}]}
UFC = {"events": [{"date": "2026-12-05T18:00Z", "competitions": [{"date": "2026-12-05T18:00Z",
       "status": {"type": {"completed": True}}, "competitors": [
           {"winner": False, "athlete": {"displayName": "Israel Adesanya"}},
           {"winner": True, "athlete": {"displayName": "Roman Kopylov"}}]}]}]}


def test_parse_and_settle_football():
    res = results.parse("football", SOCCER)
    assert res[0]["hs"] == 3 and res[0]["winner"] == "home"
    b = _bet("football", "Chelsea FC", "Liverpool", [("1X2", "1", "", 15000), ("1X2", "X", "", 14000), ("1X2", "2", "", 14500)])
    hit = results.find(b, res)
    assert hit and results.outcome(b, *hit) == 0
    ou = _bet("football", "Liverpool", "Chelsea", [("OU", "O", "2.5", 11000), ("OU", "U", "2.5", 10900)])
    hit = results.find(ou, res)
    assert hit[1] is True and results.outcome(ou, *hit) == 0
    bt = _bet("football", "Chelsea", "Liverpool", [("BTTS", "Y", "", 11000), ("BTTS", "N", "", 10900)])
    assert results.outcome(bt, *results.find(bt, res)) == 1


def test_mma_winner_and_settle_open():
    res = results.parse("mma", UFC)
    b = _bet("mma", "Adesanya, Israel", "Kopylov, Roman", [("WIN2", "1", "", 12000), ("WIN2", "2", "", 12100)],
             start="2026-12-05T19:00:00+00:00")
    assert results.outcome(b, *results.find(b, res)) == 1
    now = datetime(2026, 12, 6, 6, tzinfo=timezone.utc)
    assert results.due(b, now) and not results.due(b, datetime(2026, 12, 5, 20, tzinfo=timezone.utc))

    async def fake_fetch(pairs):
        return {"mma": res}
    results.fetch, orig = fake_fetch, results.fetch
    try:
        import asyncio
        n = asyncio.run(results.settle_open([b], settle_bet, now))
    finally:
        results.fetch = orig
    assert n == 1 and b["status"] == "settled" and b["won"] == 1 and b["profit"] == 2100 and b["auto"]


TENNIS = {"events": [{"date": "2026-12-09T00:00Z", "competitions": [], "groupings": [{"competitions": [
    {"date": "2026-12-09T15:45Z", "status": {"type": {"completed": True}}, "competitors": [
        {"winner": True, "athlete": {"displayName": "Jan Kumstat"}},
        {"winner": False, "athlete": {"displayName": "Rei Sakamoto"}}]}]}]}]}


def test_tennis_winner_from_groupings_swapped():
    res = results.parse("tennis", TENNIS)
    assert len(res) == 1 and res[0]["winner"] == "home"
    b = _bet("tennis", "Sakamoto, Rei", "Kumstat, Jan", [("WIN2", "1", "", 10800), ("WIN2", "2", "", 10700)],
             start="2026-12-09T15:45:00+00:00")
    assert results.outcome(b, *results.find(b, res)) == 1
