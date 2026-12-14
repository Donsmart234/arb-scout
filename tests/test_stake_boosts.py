"""Stake price boosts: counted for /diag, paired only with strictly matched events, capped, held back over 30%."""
import asyncio
from datetime import datetime, timedelta, timezone

import config
from books import stake
from conftest import load
from models import OddsRec
from scanner import Scanner, split_suspects
from sports import find_arbs, group_events

NOW = datetime(2026, 12, 12, 6, 30, tzinfo=timezone.utc)
KO = datetime(2026, 12, 14, 20, 0, tzinfo=timezone.utc)


def test_stake_boosts_diag_line():
    sc = Scanner()
    assert sc.stake_boosts() == "not scanned"
    b = sc.book("Stake")
    recs = stake.parse("mma", load("stake_mma_ufc335.json"), factor=1.5, max_usd=30, now=NOW)

    class H:
        pass

    async def fake_fetch(http, sports=None):
        return recs
    b.fetch = fake_fetch
    asyncio.run(sc._run_book(b, H()))
    n = len({(r.event_key or (r.home, r.away), r.market, r.line) for r in recs if r.boosted})
    assert n > 0 and sc.stake_boosts() == f"ok, {n} boosts"


def test_stake_boosts_blocked_line():
    sc = Scanner()
    b = sc.book("Stake")
    b.ok, b.status = False, "blocked (relay data 45 min old, too stale to trust)"
    assert sc.stake_boosts().startswith("blocked (")


def _boost(home, away, oc, odds, orig, tour=""):
    return OddsRec("Stake", None, "football", home, away, KO, "1X2", "", oc, odds, boosted=True, boost_max_stake=20,
                   currency="USD", orig_odds=orig, tournament=tour)


def _rec(book, home, away, oc, odds, key=None, tour=""):
    return OddsRec(book, key, "football", home, away, KO, "1X2", "", oc, odds, tournament=tour)


def test_boost_pairs_with_strictly_matched_event_and_keeps_cap():
    recs = [_rec("SportyBet", "Arsenal", "Real Madrid", o, p, key="sr:match:9") for o, p in
            (("1", 2.30), ("X", 3.70), ("2", 3.10))]
    recs += [_rec("Stake", "Arsenal FC", "Real Madrid", "1", 2.25), _boost("Arsenal FC", "Real Madrid", "1", 3.37, 2.25)]
    deals = [d for d in find_arbs(group_events(recs), now=KO - timedelta(hours=5)) if d.kind == "boost"]
    assert deals
    d = deals[0]
    lg = next(x for x in d.legs if x.rec.boosted)
    assert lg.rec.boost_max_stake == 20 and lg.rec.book == "Stake"
    assert {x.rec.book for x in d.legs if not x.rec.boosted} == {"SportyBet"}


def test_boost_not_paired_with_a_different_club():
    recs = [_rec("SportyBet", "Yangon City (Women)", "Shan United (Women)", o, p, key="sr:match:7",
                 tour="Myanmar Championship. Women") for o, p in (("1", 21.0), ("X", 13.0), ("2", 1.05))]
    recs += [_rec("Stake", "Yangon United", "Shan United FC", "2", 2.4),
             _boost("Yangon United", "Shan United FC", "2", 3.6, 2.4)]
    assert not [d for d in find_arbs(group_events(recs), now=KO - timedelta(hours=5)) if d.kind == "boost"]


def test_boost_edges_up_to_30_pass_over_30_held():
    assert config.MAX_BOOST_EDGE_PCT == 30

    class D:
        def __init__(self, m):
            self.kind, self.margin, self.title, self.legs = "boost", m, "x", []
    ok, sus = split_suspects([D(21.0), D(29.9), D(31.0)])
    assert [d.margin for d in ok] == [21.0, 29.9] and len(sus) == 1
