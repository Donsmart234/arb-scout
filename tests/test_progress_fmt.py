import asyncio
from datetime import datetime, timezone

from arb import SplitLeg
from books import sportybet, stake
from conftest import load
import fmt
from progress import LiveMessage, Progress, bar, format_progress
from sports import find_arbs, group_events

NOW = datetime(2026, 12, 12, 6, 30, tzinfo=timezone.utc)


def test_bar():
    assert bar(0) == "▱▱▱▱▱▱▱▱▱▱ 0%"
    assert bar(0.5) == "▰▰▰▰▰▱▱▱▱▱ 50%"
    assert bar(1) == "▰▰▰▰▰▰▰▰▰▰ 100%"
    assert bar(1.7).endswith("100%")


def test_format_progress():
    src = [{"name": "SportyBet", "state": "ok", "count": 657, "unit": "events"},
           {"name": "1xBet", "state": "blocked", "note": "redirect 302"},
           {"name": "Stake", "state": "running"},
           {"name": "OKX", "state": "pending"},
           {"name": "FX rate", "state": "ok", "count": None, "unit": "$1 = ₦1,384"}]
    t = format_progress("🔎 Scanning…", src, 12.4)
    assert "<code>▰▰▰▰▰▰▱▱▱▱ 60%</code>" in t
    assert "Now: <b>Stake</b>" in t and "3/5" in t
    assert "✅ SportyBet · 657 events" in t
    assert "⛔ 1xBet · blocked (redirect 302)" in t
    assert "⏳ Stake…" in t and "▫️ <i>OKX</i>" in t
    assert "✅ FX rate · $1 = ₦1,384" in t
    assert "⏱ 12s" in t
    assert "⏱ 1m 15s" in format_progress("x", src, 75)


def test_progress_zero_count_is_no_data():
    p = Progress("x", ["A", "B"])
    p.start("A")
    p.done("A", "ok", 0, "events")
    p.done("B", "ok", 5, "events")
    ok, bad = p.summary_counts()
    assert ok == ["B"] and bad == ["A"]
    assert "⚠️ A · no data" in p.text()


class FakeBot:
    def __init__(self):
        self.edits = []

    async def edit_message_text(self, text, **kw):
        if self.edits and self.edits[-1] == text:
            raise Exception("Bad Request: message is not modified")
        self.edits.append(text)


def test_live_message_throttles_and_flushes_last():
    async def run():
        bot = FakeBot()
        state = {"n": 0}
        live = LiveMessage(bot, 1, 2, lambda: f"step {state['n']}", interval=0.2)
        for i in range(10):
            state["n"] = i
            live.poke()
            await asyncio.sleep(0.03)
        await live.finish("done")
        return bot.edits
    edits = asyncio.run(run())
    assert edits[-1] == "done"
    assert len(edits) <= 4          # 10 pokes in ~0.3 s -> at most a couple of throttled edits


def test_live_message_ignores_not_modified():
    async def run():
        bot = FakeBot()
        live = LiveMessage(bot, 1, 2, lambda: "same", interval=0)
        await live._edit("same")
        live.last_text = ""                # force a duplicate send -> "not modified" from Telegram
        await live._edit("same")
        await live.finish("final")
        return bot.edits
    assert asyncio.run(run())[-1] == "final"


def test_alert_text_has_wat_links_split_and_risk_line():
    recs = (stake.parse("mma", load("stake_mma_ufc335.json"), factor=1.5, max_usd=30, now=NOW)
            + sportybet.parse_events("mma", load("sportybet_pcevents_ufc335.json")))
    d = find_arbs(group_events(recs), now=NOW, min_margin=2)[0]
    d.num = 1
    t = fmt.deal_text(d, 70000, 1384.44, True)
    assert "WAT" in t and "Sun 13 Dec, 04:" in t
    assert 'href="https://stake.com/sports/mma/ufc/' in t and "sportybet.com" in t
    assert "worst case" in t and "₦" in t and "$" in t
    assert "Not financial advice" in t and "Place the boosted/rarer leg first" in t
    assert "guarantee" not in t.lower()


def test_alert_mentions_cap_when_scaled():
    recs = (stake.parse("mma", load("stake_mma_ufc335.json"), factor=1.5, max_usd=30, now=NOW)
            + sportybet.parse_events("mma", load("sportybet_pcevents_ufc335.json")))
    d = find_arbs(group_events(recs), now=NOW, min_margin=2)[0]
    t = fmt.deal_text(d, 500000, 1384.44, True)
    assert "max $30" in t and "capped" in t


def _ufc_deal():
    recs = (stake.parse("mma", load("stake_mma_ufc335.json"), factor=1.5, max_usd=30, now=NOW)
            + sportybet.parse_events("mma", load("sportybet_pcevents_ufc335.json")))
    d = find_arbs(group_events(recs), now=NOW, min_margin=2)[0]
    d.num = 1
    return d


def test_alert_layout_margin_up_top_place_lines_and_italic_risk():
    d = _ufc_deal()
    t = fmt.deal_text(d, 70000, 1384.44, True)
    lines = t.split("\n")
    assert lines[0].startswith("<b>") and f"#1 · {d.margin:+.2f}%" in lines[0]
    assert lines[1].startswith("Worst case <b>")                  # worst-case profit right under the headline
    places = [ln for ln in lines if ln.startswith("▸ Place on ")]
    assert len(places) == len(d.legs)
    assert all("<code>" in ln and " @ " in ln for ln in places)
    widths = {len(ln.split("<code>")[1].split("</code>")[0]) for ln in places}
    assert len(widths) == 1                                       # amounts/odds padded to one width
    assert "🕒 " in t and "WAT" in t
    assert lines[-1].startswith("⚠️ <i>") and lines[-1].endswith("</i>")


def test_split_text_and_money_formatting():
    d = _ufc_deal()
    t = fmt.split_text(d, 50000, 1384.44, False)
    assert t.startswith("<b>🧮 Split #1 · ₦50,000</b>")
    assert "estimate, live rate unavailable" in t and "Not financial advice" in t
    assert fmt.naira(-1234.4) == "-₦1,234" and fmt.signed_naira(500) == "+₦500" and fmt.usd(3) == "$3.00"


def test_status_icons():
    assert fmt.status_icon(True, "ok: 5 events") == "✅"
    assert fmt.status_icon(False, "blocked (403)") == "⛔"
    assert fmt.status_icon(False, "failed: Timeout") == "⛔"
    assert fmt.status_icon(False, "no data (0 prices)") == "⚠️"
    assert fmt.status_icon(False, "unavailable: API key required (401)") == "⚠️"
    assert fmt.status_icon(None, "not tried") == "▫️"
