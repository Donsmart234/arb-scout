"""Owner admin panel in the Mini App: owner-only endpoints, shared actions with the bot, nothing leaks to members."""
import asyncio
import json
import time

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

import admin
import adminops
import config
import miniapp
import plays
import refs
import stars
import subs
from state import State
from test_bot_flow import FakeScanner
from test_miniapp import TOKEN, sign

OWNER = 8590854295
ACTIONS = {"review": {"num": 1, "action": "publish"}, "grant": {"user_id": 7, "days": 30},
           "revoke": {"user_id": 7}, "member_payments": {"user_id": 7}, "refund": {"charge": "ch1"},
           "price": {"plan": "2weeks", "stars": 600}, "promo": {"plan": "monthly", "stars": 900},
           "promo_off": {}, "loyalty": {"stars": 50}, "usdt": {"on": True},
           "wd_approve": {"user_id": 7}, "wd_paid": {"user_id": 7}, "wd_reject": {"user_id": 7},
           "min": {"value": 3}, "bank": {"value": 55555}, "alerts": {"on": False}, "book": {"name": "Stake"},
           "broadcast_preview": {"text": "hi", "audience": "all"},
           "broadcast_send": {"text": "hi", "audience": "all", "n": 1, "confirm": True}}


class Bot:
    def __init__(self):
        self.sent, self.refunds = [], []

    async def send_message(self, chat_id, text, **kw):
        self.sent.append((int(chat_id), text))

    async def refund_star_payment(self, user_id, telegram_payment_charge_id):
        self.refunds.append((user_id, telegram_payment_charge_id))
        return True


def setup(bot=None):
    st, sc = State(), FakeScanner()
    st.owner = OWNER
    hooks = []

    async def hook(d):
        hooks.append(d.num)
        return 3

    async def prep():
        await sc.scan(st)
        await subs.grant(st, 7, 7)
        subs.rec(st, 7)["name"] = "Ada"
        subs.rec(st, 9)                                   # known user, never paid
        stars.st(st)["charges"]["ch1"] = {"chat": "7", "plan": "2weeks", "amount": 540, "days": 14,
                                          "at": int(time.time()), "payload": "x"}
        refs.acct(st, 7)["earned"] = 5000.0
        refs.refs(st)["wd"]["7"] = {"ngn": 5000.0, "usd": 3.3, "rate": 1500, "method": "ngn", "at": int(time.time()),
                                    "bank": "Opay", "account": "0123456789", "name": "Ada"}
    asyncio.run(prep())

    async def do_scan(progress=None):
        return {}
    w = web.Application()
    miniapp.routes(w, st, sc, do_scan, publish_hook=hook, bot=bot)
    return st, sc, w, hooks


def run_client(w, fn):
    async def go():
        async with TestClient(TestServer(w)) as c:
            return await fn(c)
    return asyncio.run(go())


def test_every_admin_endpoint_refuses_non_owner(monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_BOT_TOKEN", TOKEN)
    st, sc, w, hooks = setup(Bot())
    before = json.dumps(st.plain(), sort_keys=True, default=str)

    async def fn(c):
        out = {}
        for n, hdr in enumerate(({}, {"X-Init-Data": sign(7)}, {"X-Init-Data": sign(OWNER, token="999:other")},
                    {"X-Init-Data": sign(OWNER, age=90000)}, {"X-Init-Data": "user=%7B%22id%22%3A8590854295%7D"})):
            for a, body in ACTIONS.items():
                r = await c.post(f"/api/admin/{a}", json=body, headers=hdr)
                out[(n, a)] = (r.status, await r.json())
            for q in ("", "?ui=1"):
                r = await c.get("/api/admin" + q, headers=hdr)
                out[(n, "get" + q)] = (r.status, await r.json())
        return out
    out = run_client(w, fn)
    assert len(out) == 5 * (len(ACTIONS) + 2)
    for k, (status, body) in out.items():
        assert status == 403 and body == {"ok": False, "error": "private"}, k
    assert json.dumps(st.plain(), sort_keys=True, default=str) == before and not hooks


def test_member_page_and_api_carry_no_dev_button_or_admin_hints(monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_BOT_TOKEN", TOKEN)
    st, sc, w, _ = setup()

    async def fn(c):
        page = await (await c.get("/app")).text()
        page_admin = await (await c.get("/app?tab=admin")).text()
        h = {"X-Init-Data": sign(7)}
        prev = await (await c.get("/api/preview", headers=h)).text()
        data = await c.get("/api/data", headers=h)
        return page, page_admin, prev, data.status, await data.json()
    page, page_admin, prev, ds, dj = run_client(w, fn)
    assert page == page_admin                       # ?tab=admin serves the same member-safe page
    for bad in ("DEV", "Reddot", "devBtn", "devb", "Admin", "admin.js", "admin.css", "/api/admin/", 'id="admin"',
                "Broadcast", "data-refund", "Revoke", "Grant days", "Owner only", "OWNER", "Welcome"):
        assert bad not in page, bad
    assert page.count("/api/admin") == 1            # the single check, made only after /api/data said owner
    i = page.index("async function load(")
    assert "extras()" in page[i:page.index("\n  catch (e)", i)]
    for bad in ("admin", "DEV", "Reddot", '"ui"', "members_list", "payments", "broadcast"):
        assert bad not in prev, bad
    assert ds == 403 and dj == {"ok": False, "error": "private"}


def test_owner_gets_panel_data_and_ui(monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_BOT_TOKEN", TOKEN)
    st, sc, w, _ = setup()

    async def fn(c):
        h = {"X-Init-Data": sign(OWNER)}
        return (await (await c.get("/api/admin?ui=1", headers=h)).json(),
                await (await c.get("/api/admin", headers=h)).json())
    j, j2 = run_client(w, fn)
    assert "ui" not in j2 and "Welcome DEV Reddot" in j["ui"]["js"] and ".boot" in j["ui"]["css"]
    o = j["overview"]
    assert o["members_active"] == 1 and o["revenue"]["today"] == 540 and o["review"] == len(j["queue"]) > 0
    q = j["queue"][0]
    assert q["legs"] and "odds_age_s" in q and q["fresh"] is True and "start" in q
    ids = {m["id"]: m for m in j["members_list"]}
    assert ids["7"]["active"] and ids["7"]["plan"] == "2 Weeks" and ids["9"]["until"] is None
    assert str(OWNER) not in ids and ids["9"]["joined"]
    assert j["payments"][0]["charge"] == "ch1" and j["referrals"]["withdrawals"][0]["id"] == "7"
    assert j["pricing"]["usdt_on"] is False and j["usdt_payments"] is None
    assert j["broadcast"] == {"active": 1, "all": 2, "max": adminops.BROADCAST_MAX}
    for k in ("settings", "sources", "logs", "suspects"):
        assert k in j


def test_owner_actions_grant_price_publish_and_log(monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_BOT_TOKEN", TOKEN)
    b = Bot()
    st, sc, w, hooks = setup(b)
    until0 = subs.subs(st)["7"]["until"]

    async def fn(c):
        h = {"X-Init-Data": sign(OWNER)}
        out = {}
        out["grant"] = await (await c.post("/api/admin/grant", json={"user_id": 7, "days": 30}, headers=h)).json()
        out["badgrant"] = (await c.post("/api/admin/grant", json={"user_id": 7, "days": 900}, headers=h)).status
        out["price"] = await (await c.post("/api/admin/price", json={"plan": "2weeks", "stars": 600}, headers=h)).json()
        out["badprice"] = (await c.post("/api/admin/price", json={"plan": "2weeks", "stars": 0}, headers=h)).status
        num = sc.deals[0].num
        out["pub"] = await (await c.post("/api/admin/review", json={"num": num, "action": "publish"}, headers=h)).json()
        out["again"] = (await c.post("/api/admin/review", json={"num": num, "action": "publish"}, headers=h)).status
        out["nodeal"] = (await c.post("/api/admin/review", json={"num": 999, "action": "publish"}, headers=h)).status
        out["unknown"] = (await c.post("/api/admin/nope", json={}, headers=h)).status
        return out
    out = run_client(w, fn)
    assert out["grant"]["ok"] and abs(subs.subs(st)["7"]["until"] - (until0 + 30 * 86400)) < 5
    assert any(cid == 7 and "You're in" in t for cid, t in b.sent)          # member told, like /grant
    assert out["badgrant"] == 409
    assert out["price"]["ok"] and stars.plans(st)["2weeks"]["price"] == 600 and stars.price_for(st, "2weeks") == 600
    assert out["price"]["pricing"]["plans"][0]["price"] == 600 and out["badprice"] == 409
    assert out["pub"]["ok"] and out["pub"]["msg"].startswith("Published, sent to 3")
    assert plays.status(st, sc.deals[0]) == "published" and hooks == [sc.deals[0].num]
    assert out["again"] == 409 and out["nodeal"] == 404 and out["unknown"] == 404
    acts = adminops.recent_actions(st)
    names = [(a["action"], a["src"], a["ok"]) for a in acts]
    assert ("grant", "app", True) in names and ("price", "app", True) in names and ("publish", "app", True) in names
    assert ("grant", "app", False) in names                                 # the refused 900 days


def test_owner_revoke_refund_withdrawals_settings(monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_BOT_TOKEN", TOKEN)
    b = Bot()
    st, sc, w, _ = setup(b)

    async def fn(c):
        h = {"X-Init-Data": sign(OWNER)}
        p = lambda a, body: c.post(f"/api/admin/{a}", json=body, headers=h)  # noqa: E731
        out = {}
        out["mp"] = await (await p("member_payments", {"user_id": 7})).json()
        out["refund"] = (await p("refund", {"charge": "ch1"})).status
        out["refund2"] = (await p("refund", {"charge": "ch1"})).status
        out["revoke"] = (await p("revoke", {"user_id": 7})).status
        out["wa"] = (await p("wd_approve", {"user_id": 7})).status
        out["wa2"] = (await p("wd_approve", {"user_id": 7})).status
        out["wp"] = (await p("wd_paid", {"user_id": 7})).status
        out["wr"] = (await p("wd_reject", {"user_id": 7})).status
        out["min"] = (await p("min", {"value": 2.5})).status
        out["badmin"] = (await p("min", {"value": 99})).status
        out["alerts"] = (await p("alerts", {"on": False})).status
        out["usdt"] = (await p("usdt", {"on": True})).status
        out["loy"] = (await p("loyalty", {"stars": 40, "on": False})).status
        return out
    out = run_client(w, fn)
    assert out["mp"]["stars"][0]["charge"] == "ch1"
    assert out["refund"] == 200 and b.refunds == [(7, "ch1")] and stars.find_charge(st, "ch1")["refunded_at"]
    assert out["refund2"] == 409
    assert out["revoke"] == 200 and subs.subs(st)["7"]["until"] == 0
    assert out["wa"] == 200 and out["wa2"] == 409 and out["wp"] == 200 and refs.balance(st, 7) == 0
    assert out["wr"] == 409                                                    # already handled
    assert out["min"] == 200 and st["min"] == 2.5 and out["badmin"] == 409
    assert out["alerts"] == 200 and adminops.alerts_on(st) is False
    assert out["usdt"] == 200 and stars.usdt_on(st)
    assert out["loy"] == 200 and stars.loyalty_off(st) == 40 and st.data["loyalty"]["on"] is False


def test_broadcast_never_sends_without_confirm(monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_BOT_TOKEN", TOKEN)
    b = Bot()
    st, sc, w, _ = setup(b)

    async def fn(c):
        h = {"X-Init-Data": sign(OWNER)}
        p = lambda a, body: c.post(f"/api/admin/{a}", json=body, headers=h)  # noqa: E731
        out = {"prev": await (await p("broadcast_preview", {"text": "Hello <b>all</b>", "audience": "active"})).json()}
        out["noconfirm"] = (await p("broadcast_send", {"text": "x", "audience": "active", "n": 1})).status
        out["wrong_n"] = (await p("broadcast_send", {"text": "x", "audience": "active", "n": 5, "confirm": True})).status
        out["empty"] = (await p("broadcast_preview", {"text": "  ", "audience": "all"})).status
        out["sent_before"] = len(b.sent)
        out["send"] = await (await p("broadcast_send", {"text": "Hello <b>all</b>", "audience": "active", "n": 1,
                                                        "confirm": True})).json()
        return out
    out = run_client(w, fn)
    assert out["prev"]["n"] == 1 and out["sent_before"] == 0
    assert out["noconfirm"] == 409 and out["wrong_n"] == 409 and out["empty"] == 409
    assert out["send"]["result"] == {"sent": 1, "failed": 0, "total": 1}
    assert b.sent == [(7, "Hello &lt;b&gt;all&lt;/b&gt;")]                   # active member only, never the owner


def test_bot_and_app_share_the_same_actions():
    b = Bot()
    st, sc, w, _ = setup(b)

    async def go():
        await admin.apply_value(b, st, "grant", "9 14")
        await admin.apply_value(b, st, "p2weeks", "700")
        await admin.apply_value(b, st, "min", "1.5")
    asyncio.run(go())
    acts = [(a["action"], a["src"]) for a in adminops.recent_actions(st)]
    assert ("grant", "bot") in acts and ("price", "bot") in acts and ("min margin", "bot") in acts
    assert subs.active(st, 9) and stars.plans(st)["2weeks"]["price"] == 700 and st["min"] == 1.5


def test_panel_settings_survive_a_restart(tmp_path):
    st = State(path=str(tmp_path / "s.json"))
    st.owner = OWNER
    stars.set_price(st, "2weeks", 777)
    adminops.set_usdt(st, True, src="app")
    adminops.set_alerts(st, False, src="app")
    st.save_file()
    st2 = State(path=str(tmp_path / "s.json"))
    st2.load_file()
    assert stars.plans(st2)["2weeks"]["price"] == 777 and stars.usdt_on(st2) and not adminops.alerts_on(st2)
    assert adminops.recent_actions(st2)[0]["action"] == "alerts"


def test_error_log_hides_tokens():
    assert "abc" not in adminops.redact("GET https://bsc.nodereal.io/v1/abcdefabcdefabcdefabcdefabcdef12 failed")
    assert adminops.redact("bot 123456789:AAHxyzxyzxyzxyzxyzxyzxyzxyzxyz1 err") == "bot [hidden] err"
    assert adminops.redact("x?key=s3cr3t&y=1") == "x?[hidden]&y=1"
