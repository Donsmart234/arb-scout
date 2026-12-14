"""Regression: 2026-12-14 the owner queue showed +90.6% on "Yangon United vs Shan United FC" because 1xBet's
"Yangon City (Women)" (Myanmar Championship. Women) was joined to MSport's "Yangon United"."""
import time
from datetime import datetime, timedelta, timezone

import config
import plays
from matching import kinds_clash, league_match, markers, same_event
from models import OddsRec
from scanner import split_suspects
from sports import find_arbs, group_events

NOW = datetime(2026, 12, 14, 6, 0, tzinfo=timezone.utc)
KO = NOW + timedelta(hours=3)


def rec(book, home, away, outcome, odds, key=None, tour="", start=KO):
    return OddsRec(book, key, "football", home, away, start, "1X2", "", outcome, odds, tournament=tour)


def yangon_recs():
    return [
        rec("MSport", "Yangon United", "Shan United FC", "1", 1.45, key="sr:match:111", tour="Myanmar National League"),
        rec("MSport", "Yangon United", "Shan United FC", "X", 4.10, key="sr:match:111", tour="Myanmar National League"),
        rec("MSport", "Yangon United", "Shan United FC", "2", 2.50, key="sr:match:111", tour="Myanmar National League"),
        rec("1xBet", "Yangon City (Women)", "Shan United (Women)", "1", 21.0, tour="Myanmar Championship. Women"),
        rec("1xBet", "Yangon City (Women)", "Shan United (Women)", "X", 13.0, tour="Myanmar Championship. Women"),
        rec("1xBet", "Yangon City (Women)", "Shan United (Women)", "2", 1.02, tour="Myanmar Championship. Women"),
    ]


def test_yangon_city_women_not_joined_to_yangon_united():
    evs = group_events(yangon_recs())
    assert len(evs) == 2
    assert all(len({r.book for r in ev.recs}) == 1 for ev in evs)
    assert not [d for d in find_arbs(evs, now=NOW) if "Yangon" in d.title]


def test_each_rule_rejects_on_its_own():
    # City vs United, no markers anywhere
    assert kinds_clash("Yangon United", "Yangon City")
    assert same_event("Yangon United", "Shan United FC", KO, "Yangon City", "Shan United", KO, sport="football") is None
    # same club name, women on one side only
    assert markers("Yangon United (Women)") != markers("Yangon United")
    assert same_event("Yangon United", "Shan United FC", KO, "Yangon United (Women)", "Shan United (Women)", KO,
                      sport="football") is None
    # women marker only in the league name still counts
    assert same_event("Yangon United", "Shan United", KO, "Yangon United", "Shan United", KO, sport="football",
                      league1="Myanmar National League", league2="Myanmar Championship. Women") is None
    for m in ("U21", "U19", "Reserves", "II", "Youth"):
        assert same_event("Chelsea", "Arsenal", KO, f"Chelsea {m}", f"Arsenal {m}", KO, sport="football") is None


def test_kickoff_window_10_min_or_same_league():
    late = KO + timedelta(minutes=20)
    assert same_event("Chelsea", "Arsenal", KO, "Chelsea", "Arsenal", KO + timedelta(minutes=9), sport="football")
    assert same_event("Chelsea", "Arsenal", KO, "Chelsea", "Arsenal", late, sport="football") is None
    assert league_match("Premier League", "England. Premier League")
    assert same_event("Chelsea", "Arsenal", KO, "Chelsea", "Arsenal", late, sport="football",
                      league1="Premier League", league2="England. Premier League") == "same"
    assert same_event("Chelsea", "Arsenal", KO, "Chelsea", "Arsenal", KO + timedelta(minutes=40), sport="football",
                      league1="Premier League", league2="Premier League") is None


def test_genuine_matches_still_join():
    assert same_event("Manchester United", "Chelsea FC", KO, "Man Utd", "Chelsea", KO, sport="football") == "same"
    assert same_event("Shan United FC", "Yangon United", KO, "Yangon United", "Shan United", KO,
                      sport="football") == "swapped"
    assert same_event("Arsenal W", "Chelsea W", KO, "Arsenal (Women)", "Chelsea Women", KO, sport="football") == "same"
    assert same_event("Leicester City", "Hull City", KO, "Leicester", "Hull", KO, sport="football") == "same"
    assert same_event("Real Madrid", "Getafe", KO, "Atletico Madrid", "Getafe", KO, sport="football") is None


def test_boost_cap_is_separate():
    assert config.MAX_EDGE_PCT == 15 and config.MAX_BOOST_EDGE_PCT >= 20


def test_edge_over_15_is_suspect_not_queued():
    # force the old bad join: same names on both books so the fake prices group together
    bad = [r for r in yangon_recs()]
    for r in bad:
        r.home, r.away, r.tournament = "Yangon United", "Shan United FC", "Myanmar National League"
    deals = find_arbs(group_events(bad), now=NOW)
    assert deals and max(d.margin for d in deals) > 15
    ok, sus = split_suspects(deals)
    assert not [d for d in ok if d.margin > config.MAX_EDGE_PCT]
    assert sus and sus[0]["margin"] > 15 and "not queued" in sus[0]["reason"]
    assert {lg["book"] for lg in sus[0]["legs"]} == {"MSport", "1xBet"}


def test_publish_refuses_edge_over_cap():
    bad = yangon_recs()
    for r in bad:
        r.home, r.away, r.tournament = "Yangon United", "Shan United FC", "Myanmar National League"
    d = max(find_arbs(group_events(bad), now=NOW), key=lambda x: x.margin)

    class St:
        data = {}

    class Sc:
        last_scan = {"at": datetime.now(timezone.utc).isoformat()}
        relay_used = {}

    try:
        plays.publish(St(), d, Sc(), now=time.time())
    except ValueError as e:
        assert "looks wrong" in str(e) or "20 min" in str(e)
    else:
        raise AssertionError("published a >15% edge")
