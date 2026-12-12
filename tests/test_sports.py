from dataclasses import replace
from datetime import datetime, timezone

from books import sportybet, stake
from conftest import load
from models import OddsRec
from sports import find_arbs, group_events

NOW = datetime(2026, 12, 12, 6, 30, tzinfo=timezone.utc)


def ufc_recs():
    return (stake.parse("mma", load("stake_mma_ufc335.json"), factor=1.5, max_usd=30, now=NOW)
            + sportybet.parse_events("mma", load("sportybet_pcevents_ufc335.json")))


def test_ufc335_boost_arbs_found():
    deals = find_arbs(group_events(ufc_recs()), now=NOW, min_margin=2)
    boost = [d for d in deals if d.kind == "boost"]
    titles = {d.title for d in boost}
    assert "Alex Pereira vs Sergei Pavlovich" in titles and "Charles Oliveira vs Diego Lopes" in titles
    per = next(d for d in boost if "Pereira" in d.title)
    assert per.margin > 10
    assert sum(1 for lg in per.legs if lg.rec.boosted) == 1
    assert {lg.rec.book for lg in per.legs} == {"Stake", "SportyBet"}
    # no pure arb without the boost
    assert not [d for d in deals if d.kind == "sport"]


def test_time_window_excludes_soon_and_far():
    recs = ufc_recs()
    late = datetime(2026, 12, 13, 2, 55, tzinfo=timezone.utc)   # 5 min before Pereira
    assert not [d for d in find_arbs(group_events(recs), now=late) if "Pereira" in d.title]
    early = datetime(2026, 12, 9, 0, 0, tzinfo=timezone.utc)    # > 72 h before
    assert not find_arbs(group_events(recs), now=early)


def test_loose_book_matched_by_name_and_swapped():
    t = datetime(2026, 12, 13, 3, 0, tzinfo=timezone.utc)
    a = OddsRec("SportyBet", "sr:match:1", "mma", "Pereira, Alex", "Pavlovich, Sergei", t, "WIN2", "", "1", 2.0)
    b = replace(a, outcome="2", odds=1.8)
    x = OddsRec("1xBet", None, "mma", "Sergei Pavlovich", "Alex Pereira", t, "WIN2", "", "1", 2.4)  # Pavlovich
    evs = group_events([a, b, x])
    assert len(evs) == 1
    moved = [r for r in evs[0].recs if r.book == "1xBet"][0]
    assert moved.outcome == "2" and moved.odds == 2.4
    deals = find_arbs(evs, now=NOW)
    assert deals and deals[0].kind == "sport" and deals[0].margin > 0


def test_two_way_and_three_way_not_mixed():
    t = datetime(2026, 12, 13, 3, 0, tzinfo=timezone.utc)
    r = lambda bk, mk, oc, o: OddsRec(bk, "sr:match:9", "mma", "A B", "C D", t, mk, "", oc, o)
    recs = [r("SportyBet", "WIN2", "1", 2.3), r("MSport", "WIN2", "2", 1.9),
            r("1xBet", "WIN3", "1", 2.6), r("1xBet", "WIN3", "X", 50.0), r("1xBet", "WIN3", "2", 1.7)]
    deals = find_arbs(group_events(recs), now=NOW)
    for d in deals:
        assert len({lg.rec.market for lg in d.legs}) == 1
    w2 = [d for d in deals if d.data["market"] == "WIN2"]
    assert w2 and any("3-way" in n for n in w2[0].data["notes"])
