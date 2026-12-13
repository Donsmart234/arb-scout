import asyncio
import time
import types
from datetime import datetime, timedelta, timezone

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

import bot
import config
import miniapp
import plays
import subs
from state import State
from test_bot_flow import FakeBot, FakeScanner
from test_miniapp import TOKEN, sign


class Reply:
    def __init__(self, b):
        self.b = b
        self.message_id = 1

    async def reply_text(self, text, **kw):
        self.b.sent.append(text)


def setup_scanned():
    async def run():
        st, sc = State(), FakeScanner()
        st.owner = 42
        await sc.scan(st)
        await subs.grant(st, 7, 7)            # 7 is a paying member, 8 a stranger
        return st, sc
    return asyncio.run(run())


def test_miniapp_rejects_members_and_strangers_on_admin_endpoints(monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_BOT_TOKEN", TOKEN)
    st, sc = setup_scanned()
    bank0 = st["bank"]
    calls = {"scan": 0}

    async def run_scan(_log):
        calls["scan"] += 1
        return {}

    async def run():
        w = web.Application()
        miniapp.routes(w, st, sc, run_scan)
        c = TestClient(TestServer(w))
        await c.start_server()
        out = {}
        try:
            for who in (7, 8):
                h = {"X-Init-Data": sign(who)}
                for method, path, body in (("post", "/api/scan", {}), ("post", "/api/bank", {"bank": 999999}),
                                           ("post", "/api/review", {"num": 1, "action": "publish"}),
                                           ("post", "/api/bets/settle", {"id": "x", "result": 0}),
                                           ("post", "/api/bets", {"num": 1}), ("post", "/api/clear", {}),
                                           ("get", "/api/data", None), ("get", "/api/relay-setup", None),
                                           ("get", "/api/scan/log", None)):
                    r = await (c.post(path, json=body, headers=h) if method == "post" else c.get(path, headers=h))
                    out[(who, path)] = r.status
            r = await c.post("/api/review", json={"num": 1, "action": "publish"}, headers={"X-Init-Data": sign(42)})
            out["owner_publish"] = r.status
        finally:
            await c.close()
        return out
    out = asyncio.run(run())
    assert all(v == 403 for k, v in out.items() if k != "owner_publish"), out
    assert out["owner_publish"] == 200
    assert st["bank"] == bank0 and calls["scan"] == 0 and sc.deals


def test_bot_rejects_member_admin_commands():
    st, sc = setup_scanned()
    b = FakeBot()
    bank0, min0 = st["bank"], st["min"]

    def upd(chat_id):
        return types.SimpleNamespace(effective_chat=types.SimpleNamespace(id=chat_id, type="private"),
                                     effective_message=Reply(b), callback_query=None, effective_user=None)

    def ctx(args):
        return types.SimpleNamespace(bot=b, args=args,
                                     application=types.SimpleNamespace(bot_data={"state": st, "scanner": sc}))

    async def run():
        for fn, args in ((bot.scan_cmd, []), (bot.min_cmd, ["9"]), (bot.books_cmd, []), (bot.subs_cmd, []),
                         (bot.grant_cmd, ["8", "30"]), (bot.revoke_cmd, ["7"]), (bot.payout_cmd, ["7"]),
                         (bot.payinfo_cmd, []), (bot.stake_cmd, ["5000"])):
            await fn(upd(7), ctx(args))
    asyncio.run(run())
    assert st["bank"] == bank0 and st["min"] == min0 and not subs.active(st, 8) and subs.active(st, 7)
    assert all("admin command" in t for t in b.sent) and len(b.sent) == 9


def test_member_cannot_publish_via_buttons():
    st, sc = setup_scanned()
    b = FakeBot()

    class Q:
        def __init__(self, data, chat_id):
            self.data, self.message = data, types.SimpleNamespace(chat_id=chat_id, message_id=5)
            self.answers = []

        async def answer(self, *a, **k):
            self.answers.append(a)
    q = Q("pub:1", 7)
    c = types.SimpleNamespace(bot=b, args=[], application=types.SimpleNamespace(bot_data={"state": st, "scanner": sc}))
    asyncio.run(bot.on_button(types.SimpleNamespace(callback_query=q, effective_chat=types.SimpleNamespace(id=7),
                                                    effective_message=None), c))
    assert plays.status(st, sc.deals[0]) == "new" and subs.visible(st, sc) == []


def test_published_play_expires_after_20_minutes():
    st, sc = setup_scanned()
    d = sc.deals[0]
    plays.publish(st, d, sc)
    assert d in subs.visible(st, sc)
    d.found_at = datetime.now(timezone.utc) - timedelta(minutes=21)
    assert d not in subs.visible(st, sc)
    exp = plays.expired(st, sc)
    assert any(e["key"] == d.key for e in exp)
    text, _ = subs.list_view(st, sc, 7)
    assert "Expired" in text
    with pytest.raises(ValueError):
        plays.publish(st, sc.deals[1] if len(sc.deals) > 1 else d, sc, now=time.time() + 3600)
