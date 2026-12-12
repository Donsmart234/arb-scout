import asyncio
import gzip
import json
import time

from aiohttp.test_utils import TestClient, TestServer

import config
import main
from books import stake
from books.stake import Stake
from conftest import load
from net import Blocked
from relay import RelayCache, ReplayHttp, age_text, call_key
from scanner import Scanner
from state import MARKER, MSG_LANG, MSG_PREFIX, STATE_ID, State
from store import MemoryStore


# ---------------- relay
class BlockedHttp:
    used, budget = 0, 99

    async def get(self, url, **kw):
        raise Blocked("HTTP 403")

    async def post(self, url, body, **kw):
        raise Blocked("HTTP 403")

    async def close(self):
        pass


def stake_calls():
    """What remote_fetch would record for Stake MMA."""
    tl, fl = stake.LIMITS["mma"]
    body = {"query": stake.QUERY, "variables": {"sport": "mma", "tl": tl, "fl": fl}}
    return [{"k": call_key("POST", stake.URL, body), "r": load("stake_mma_ufc335.json")}]


def test_call_key_ignores_bankroll_filters():
    a = call_key("POST", "u", {"side": "1", "amount": "70000"})
    assert a == call_key("POST", "u", {"side": "1", "amount": ""})
    assert a != call_key("POST", "u", {"side": "0", "amount": ""})


def test_replay_answers_recorded_and_blocks_unknown():
    async def run():
        h = ReplayHttp(stake_calls())
        tl, fl = stake.LIMITS["mma"]
        d = await h.post(stake.URL, {"query": stake.QUERY, "variables": {"sport": "mma", "tl": tl, "fl": fl}})
        assert d["data"]
        try:
            await h.get("https://x")
            raise AssertionError
        except Blocked:
            pass
    asyncio.run(run())


def test_cache_keeps_fresher_and_expires():
    c = RelayCache()
    assert c.put("Stake", 1000, [{"k": "a", "r": 1}])
    assert not c.put("Stake", 900, [{"k": "b", "r": 2}])      # older copy ignored
    assert c.data["Stake"]["at"] == 1000
    assert not c.put("Nope", 2000, [{"k": "a", "r": 1}])
    assert c.http("Stake", now=1000 + 15 * 60) is not None
    assert c.http("Stake", now=1000 + 25 * 60) is None          # odds older than 20 min are never used
    assert c.put("Binance", 1000, [{"k": "a", "r": 1}])
    assert c.http("Binance", now=1000 + 50 * 60) is not None and c.http("Binance", now=1000 + 2 * 3600) is None
    assert c.stale(["Stake"], now=1000 + 31 * 60) and not c.stale(["Stake"], now=1000 + 10 * 60)
    assert not c.stale((), now=0)
    assert age_text(12 * 60 + 5) == "12 min old"


def test_scanner_falls_back_to_relay_when_blocked():
    async def run():
        sc = Scanner()
        b = sc.book("Stake")
        try:
            await sc._fetch(b, BlockedHttp(), ["mma"])
            raise AssertionError("should raise without relay data")
        except Blocked:
            pass
        sc.relay.put("Stake", time.time() - 12 * 60, stake_calls())
        recs = []
        orig = stake.parse
        stake.parse = lambda sport, payload, **kw: orig(sport, payload, now=__import__("datetime").datetime(
            2026, 12, 12, 6, 30, tzinfo=__import__("datetime").timezone.utc))
        try:
            recs, via = await sc._fetch(b, BlockedHttp(), ["mma"])
        finally:
            stake.parse = orig
        assert recs and via == "via relay, 12 min old"
    asyncio.run(run())


def test_ingest_endpoint_auth_and_store():
    config.SCAN_TOKEN = "t0k"

    async def run():
        st, sc = State(), Scanner()
        app = main.build_web(None, st, sc)
        async with TestClient(TestServer(app)) as cl:
            body = gzip.compress(json.dumps({"sources": {"Stake": {"at": time.time(), "calls": stake_calls()}}})
                                 .encode())
            r = await cl.post("/ingest", data=body)
            assert r.status == 403
            r = await cl.post("/ingest", data=body, headers={"X-Scan-Token": "t0k", "X-Encoding": "gzip"})
            assert r.status == 200 and (await r.json())["stored"]["Stake"] == 1
            r = await cl.post("/ingest", data=b"junk", headers={"X-Scan-Token": "t0k"})
            assert r.status == 400
            r = await cl.get("/diag?probe=0&token=t0k")
            d = await r.json()
            assert r.status == 200 and d["relay"]["Stake"]["calls"] == 1
            r = await cl.get("/diag?probe=0&token=bad")
            assert r.status == 403
    asyncio.run(run())


def test_summary_names_relay_sources():
    import bot
    from progress import Progress

    class S:
        deals, relay_used = [], {}
    p = Progress("x", ["Stake"])
    p.start("Stake")
    p.done("Stake", "ok", 3, "events")
    t = bot.summary_text(S(), p, {"seconds": 5, "events": 3, "relay": {"Stake": "via relay, 12 min old"}})
    assert "📡 Stake · via relay, 12 min old" in t


# ---------------- state persistence
class Chat:
    def __init__(self, pm):
        self.pinned_message = pm


class PM:
    def __init__(self, mid, text):
        self.message_id, self.text = mid, text


class TgBot:
    def __init__(self, pinned=None, desc=None, msgs=None):
        self.pinned, self.desc, self.msgs = pinned, dict(desc or {}), dict(msgs or {})
        self.unpinned, self.deleted, self.sent, self.edited = [], [], [], []

    async def get_my_description(self, language_code=None):
        return type("D", (), {"description": self.desc.get(language_code, "")})()

    async def set_my_description(self, description="", language_code=None):
        self.desc[language_code] = description

    async def get_chat(self, cid):
        return Chat(self.pinned)

    async def unpin_chat_message(self, chat_id=None, message_id=None):
        self.unpinned.append(message_id)
        self.pinned = None

    async def delete_message(self, chat_id=None, message_id=None):
        self.deleted.append(message_id)

    async def edit_message_reply_markup(self, chat_id=None, message_id=None, reply_markup=None):
        return PM(message_id, self.msgs.get(message_id, ""))

    async def edit_message_text(self, text, chat_id=None, message_id=None):
        self.edited.append((message_id, text))

    async def send_message(self, chat_id, text, **kw):
        self.sent.append(text)
        return PM(500 + len(self.sent), text)


def legacy(bank=10000):
    s = State(store=MemoryStore())
    s["bank"], s["min"] = bank, 3
    return s.compact()


def owned(state):
    state.owner = 42
    return state


def test_migrates_pinned_state_to_supabase_then_deletes_it():
    async def run():
        store = MemoryStore()
        b = TgBot(pinned=PM(7, legacy()))
        st = owned(State(store=store))
        await st.load(b)
        assert st["bank"] == 10000 and st["min"] == 3 and st.backend == "supabase"
        assert store.rows[STATE_ID]["data"]["bank"] == 10000 and store.rows[STATE_ID]["kind"].startswith("arb:")
        assert b.unpinned == [7] and b.deleted == [7]
        st["bank"] = 20000
        await st.save()
        assert store.rows[STATE_ID]["data"]["bank"] == 20000 and not b.sent and not b.edited
        # next start: comes from Supabase, nothing touched in the chat
        b2, st2 = TgBot(), owned(State(store=store))
        await st2.load(b2)
        assert st2["bank"] == 20000 and not b2.deleted
    asyncio.run(run())


def test_supabase_failure_keeps_message_but_unpins():
    async def run():
        store = MemoryStore()
        store.fail_save = True
        b = TgBot(pinned=PM(7, legacy()))
        st = owned(State(store=store))
        await st.load(b)
        assert st["bank"] == 10000 and st.backend == "telegram"
        assert b.unpinned == [7] and b.deleted == [] and b.desc[MSG_LANG] == f"{MSG_PREFIX}7"
    asyncio.run(run())


def test_fallback_without_supabase_unpins_and_reads_by_pointer():
    async def run():
        none = MemoryStore()
        none.remote = False
        b = TgBot(pinned=PM(7, legacy()))
        st = owned(State(store=none))
        await st.load(b)
        assert st["bank"] == 10000 and b.unpinned == [7] and not b.deleted
        assert b.desc[MSG_LANG] == f"{MSG_PREFIX}7"
        st["bank"] = 15000
        await st.save()
        assert b.edited and b.edited[-1][0] == 7 and not b.sent
        # restart: nothing pinned, read through the pointer
        b2 = TgBot(desc={MSG_LANG: f"{MSG_PREFIX}7"}, msgs={7: b.edited[-1][1]})
        st2 = owned(State(store=none))
        await st2.load(b2)
        assert st2["bank"] == 15000 and st2["pin_id"] == 7 and not b2.unpinned
        # later the Supabase env vars are added: migrate from the pointer message, then delete it
        store = MemoryStore()
        b3 = TgBot(desc={MSG_LANG: f"{MSG_PREFIX}7"}, msgs={7: b.edited[-1][1]})
        st3 = owned(State(store=store))
        await st3.load(b3)
        assert st3["bank"] == 15000 and store.rows[STATE_ID]["data"]["bank"] == 15000
        assert b3.deleted == [7] and b3.desc[MSG_LANG] == ""
    asyncio.run(run())


def test_new_owner_without_supabase_sends_unpinned_message():
    async def run():
        none = MemoryStore()
        none.remote = False
        b = TgBot()
        st = State(store=none)
        await st.load(b)
        await st.claim(42)
        assert b.sent and b.sent[0].startswith(MARKER) and not b.unpinned
        assert b.desc[MSG_LANG].startswith(MSG_PREFIX)
    asyncio.run(run())


def test_stake_partial_errors_keep_other_fixtures():
    from datetime import datetime, timezone
    p = load("stake_mma_ufc335.json")
    p = dict(p, errors=[{"path": ["slugSport", "tournamentList", 3], "message": "Please try again in a few minutes."}])
    assert stake.parse("mma", p, now=datetime(2026, 12, 12, 6, 30, tzinfo=timezone.utc))
    try:
        stake.parse("mma", {"errors": [{"message": "x"}], "data": None})
        raise AssertionError
    except RuntimeError:
        pass
