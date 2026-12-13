from datetime import datetime, timedelta, timezone

import preview
from state import State
from test_bot_flow import FakeScanner, NOW
import asyncio


def bet(start, status="settled", won=0, title="Old A vs Old B"):
    return {"id": title, "title": title, "sport": "football", "start": start.isoformat(), "status": status, "won": won,
            "total_ngn": 50000, "legs": [{"book": "SportyBet", "pick": "Old A", "odds": 2.2, "stake_ngn": 23000},
                                         {"book": "Stake", "pick": "Draw or Old B", "odds": 1.95, "stake_ngn": 27000}]}


def test_example_is_never_recent_and_is_rescaled():
    now = datetime(2026, 12, 13, 9, 0, tzinfo=timezone.utc)
    st = State()
    st["bets"] = [bet(now - timedelta(minutes=5), status="open", title="Live X vs Live Y"),
                  bet(now + timedelta(hours=3), status="open", title="Future X vs Future Y"),
                  bet(now - timedelta(days=2), title="Old A vs Old B")]
    ex = preview.example(st, now)
    assert ex["title"] == "Old A vs Old B" and not ex["demo"]
    assert ex["total_ngn"] == 10000 and not ex["void"]   # standard bank: the owner's own stakes never show
    t = preview.example_text(ex)
    assert "Example, expired" in t and "Live X" not in t and "members only" in t


def test_example_never_reveals_how_the_play_is_built():
    now = datetime(2026, 12, 13, 9, 0, tzinfo=timezone.utc)
    st = State()
    st["bets"] = [bet(now - timedelta(days=2), title="Old A vs Old B")]
    for ex in (preview.example(st, now), preview.example(State())):
        assert set(ex) == set(preview.PUBLIC_KEYS)
        blob = (str(ex) + preview.example_text(ex) + preview.steps_text()).lower()
        for bad in ("sportybet", "stake ", "book a", "book b", "draw or", "@", "legs", "odds", "cover", "both",
                    "every outcome", "hedge", "arbitrage", "sure", "guarantee", "bookmaker", "bookie"):
            assert bad not in blob, bad
        assert "result:" in preview.example_text(ex).lower() and "%" in preview.example_text(ex)


def test_risk_text_does_not_hint_the_method():
    import subs
    assert "limit" not in subs.risk().lower() and "bookmaker" not in subs.pitch().lower()


def test_demo_when_no_past_play():
    st = State()
    ex = preview.example(st)
    assert ex["demo"] and "Example, expired" in preview.example_text(ex)


def test_locked_cards_show_sport_only():
    async def run():
        st, sc = State(), FakeScanner()
        await sc.scan(st)
        return st, sc
    st, sc = asyncio.run(run())
    assert preview.locked(st, sc) == []          # unpublished deals never count
    import plays
    for d in sc.deals:
        plays.publish(st, d, sc)
    items = preview.locked(st, sc)
    assert items and all(set(i) == {"sport"} for i in items)
    t = preview.locked_text(items)
    assert "Members only" in t and "Stake" not in t and "SportyBet" not in t and "%" not in t
