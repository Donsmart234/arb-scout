import asyncio
from datetime import datetime, timezone

from aiohttp.test_utils import TestClient, TestServer

import bot
import config
from books import sportybet, stake
from conftest import load
from sports import find_arbs, group_events
from state import State

NOW = datetime(2026, 12, 12, 6, 30, tzinfo=timezone.utc)


class Msg:
    def __init__(self, i):
        self.message_id = i


class FakeBot:
    def __init__(self):
        self.sent, self.edits = [], []

    async def send_message(self, chat_id, text, **kw):
        self.sent.append(text)
        return Msg(len(self.sent))

    async def edit_message_text(self, text, **kw):
        self.edits.append(text)


class FakeScanner:
    def __init__(self):
        self.lock = asyncio.Lock()
        self.fx = (1384.44, True)
        self.deals, self.last_scan, self.books, self.other_status = [], {}, [], {}

    def source_names(self, state):
        return ["FX rate", "SportyBet", "Stake"]

    async def scan(self, state, min_margin=None, progress=None):
        recs = (stake.parse("mma", load("stake_mma_ufc335.json"), factor=1.5, max_usd=30, now=NOW)
                + sportybet.parse_events("mma", load("sportybet_pcevents_ufc335.json")))
        for name, n in (("FX rate", None), ("SportyBet", 2), ("Stake", 3)):
            if progress:
                progress.start(name)
                await asyncio.sleep(0.01)
                progress.done(name, "ok", n, "events")
        self.deals = find_arbs(group_events(recs), now=NOW, min_margin=state["min"])
        for i, d in enumerate(self.deals, 1):
            d.num = i
        self.last_scan = {"at": "x", "seconds": 1.0, "events": 13, "deals": len(self.deals), "prices": 1,
                          "sport_requests": 3}
        return dict(self.last_scan)


def test_manual_scan_shows_loading_then_summary_then_alerts():
    async def run():
        b, st, sc = FakeBot(), State(), FakeScanner()
        st.owner = 42
        s = await bot.run_and_alert(b, st, sc, announce_chat=42)
        return b, s
    b, s = asyncio.run(run())
    assert "Scanning" in b.sent[0] and "%" in b.sent[0]          # loading message first
    assert b.edits and "Scan done" in b.edits[-1] and "boost arbs" in b.edits[-1]
    alerts = b.sent[1:]
    assert alerts and all("Not financial advice" in a for a in alerts) and s["alerts_sent"] == len(alerts)


def test_cron_scan_sends_only_results_and_dedupes():
    async def run():
        b, st, sc = FakeBot(), State(), FakeScanner()
        st.owner = 42
        await bot.run_and_alert(b, st, sc)
        first = list(b.sent)
        await bot.run_and_alert(b, st, sc)        # same margins -> no re-alert
        return first, b
    first, b = asyncio.run(run())
    assert first and not any("Scanning" in t for t in first) and not b.edits
    assert len(b.sent) == len(first)


def test_scan_endpoint_requires_token(monkeypatch):
    monkeypatch.setattr(config, "SCAN_TOKEN", "s3cret")
    import main

    async def run():
        st, sc = State(), FakeScanner()
        client = TestClient(TestServer(main.build_web(None, st, sc)))
        await client.start_server()
        try:
            h = await client.get("/health")
            bad = await client.post("/scan", headers={"X-Scan-Token": "nope"})
            ok = await client.post("/scan", headers={"X-Scan-Token": "s3cret"})
            return h.status, bad.status, ok.status, await ok.json()
        finally:
            await client.close()
    h, bad, ok, body = asyncio.run(run())
    assert (h, bad, ok) == (200, 403, 200) and body["ok"]
