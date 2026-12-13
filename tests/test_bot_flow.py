import asyncio
import types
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
        return b, s, sc
    b, s, sc = asyncio.run(run())
    assert "Scanning" in b.sent[0] and "%" in b.sent[0]          # loading message first
    assert b.edits and "Scan done" in b.edits[-1] and "boost deals" in b.edits[-1]
    alerts = b.sent[1:]
    assert len(alerts) == 1 and "Not financial advice" in alerts[0] and s["alerts_sent"] == len(sc.deals)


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


class B:
    def __init__(self, name, ok, status):
        self.name, self.ok, self.status = name, ok, status


def test_welcome_card_and_buttons():
    st, sc = State(), FakeScanner()
    t = bot.welcome_text(st, sc)
    assert t.startswith(f"<b>🔭 {config.BRAND}</b>") and "you place the bets" in t and "Last scan: never" in t
    assert config.BRAND == "Arbix" and "Arb Scout" not in t
    assert "crypto" not in t.lower() and "Extras" not in t and "NFT" not in t
    rows = bot.welcome_kb().inline_keyboard
    labels = [b.text for r in rows for b in r]
    assert labels == ["🔍 Scan now", "📊 Deals", "💰 Set bank", "📚 Sources", "Admin"]
    assert [b.callback_data for r in rows for b in r] == ["go:scan", "go:deals", "go:bank", "go:books", "a:home"]
    sc.last_scan = {"at": "2026-12-12T06:30:00+00:00", "deals": 2}
    assert "Sat 12 Dec, 07:30 WAT · 2 open" in bot.welcome_text(st, sc)


def test_books_status_board_counts():
    st, sc = State(), FakeScanner()
    sc.books = [B("SportyBet", True, "ok: 40 events, 300 prices"), B("1xBet", False, "blocked (redirect)"),
                B("Betway", False, "no data (0 prices)"), B("Bet9ja", None, "not tried")]
    sc.other_status = {"OpenSea": {"ok": False, "status": "unavailable: API key required (401)"}}
    t = bot.books_text(st, sc)
    assert t.startswith("<b>📚 Sources</b>")
    assert "✅ 1 · ⚠️ 1 · ⛔ 1 · ▫️ 1" in t
    assert "✅ <b>SportyBet</b> · ok: 40 events" in t and "⛔ <b>1xBet</b>" in t
    for word in ("OpenSea", "Crypto", "NFT", "Binance", "crypto"):
        assert word not in t


def test_help_lists_every_command():
    for c, _ in bot.COMMANDS:
        if c not in ("start", "help"):
            assert f"/{c}" in bot.HELP
    names = [c for c, _ in bot.COMMANDS] + [c for c, _ in bot.SUB_COMMANDS]
    for gone in ("crypto", "nft", "cbank"):
        assert gone not in names and f"/{gone}" not in bot.HELP
    assert "payout" in names and "Arb Scout" not in bot.HELP and config.BRAND in bot.HELP


def test_buttons_edit_in_place_with_back():
    class Q:
        def __init__(self, data):
            self.data = data
            self.message = types.SimpleNamespace(chat_id=42, message_id=7)
            self.answered = 0

        async def answer(self, *a, **k):
            self.answered += 1

    async def run():
        b, st, sc = FakeBot(), State(), FakeScanner()
        st.owner = 42
        await bot.run_and_alert(b, st, sc, announce_chat=42)
        sent_before = len(b.sent)
        ctx = types.SimpleNamespace(bot=b, application=types.SimpleNamespace(bot_data={"state": st, "scanner": sc}))
        for data in (f"det:{sc.deals[0].num}", f"split:{sc.deals[0].num}", "back:0"):
            upd = types.SimpleNamespace(callback_query=Q(data), effective_user=types.SimpleNamespace(id=42),
                                        effective_chat=types.SimpleNamespace(id=42), effective_message=None)
            await bot.on_button(upd, ctx)
        return b, sent_before

    b, sent_before = asyncio.run(run())
    assert len(b.sent) == sent_before          # nothing new sent: everything edited in place
    assert "Tap a number" in b.edits[-1]       # back returned to the list


def test_set_bank_typed_amount_and_cancel():
    class Q:
        def __init__(self, data):
            self.data = data
            self.message = types.SimpleNamespace(chat_id=42, message_id=9)

        async def answer(self, *a, **k):
            pass

    async def run():
        b, st, sc = FakeBot(), State(), FakeScanner()
        st.owner = 42
        app = types.SimpleNamespace(bot_data={"state": st, "scanner": sc})
        ctx = types.SimpleNamespace(bot=b, application=app)
        chat = types.SimpleNamespace(id=42)

        def upd(q=None, text=None):
            msg = types.SimpleNamespace(text=text, message_id=99) if text else None
            return types.SimpleNamespace(callback_query=q, effective_chat=chat, effective_message=msg)

        await bot.on_button(upd(Q("go:bank")), ctx)
        assert "type" in b.edits[-1] and "await_bank" in app.bot_data
        await bot.on_text(upd(text="15k"), ctx)
        assert st["bank"] == 15000 and "Bank set" in b.edits[-1]
        await bot.on_button(upd(Q("go:bank")), ctx)
        await bot.on_button(upd(Q("go:home")), ctx)
        assert "await_bank" not in app.bot_data
        await bot.on_text(upd(text="5000"), ctx)       # ignored after cancel
        assert st["bank"] == 15000

    asyncio.run(run())
