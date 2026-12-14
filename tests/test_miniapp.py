import asyncio
import hashlib
import hmac
import json
import time
from urllib.parse import urlencode

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

import config
import miniapp
from state import State
from test_bot_flow import FakeScanner

TOKEN = "123:abc"


def sign(user_id, token=TOKEN, age=0):
    data = {"auth_date": str(int(time.time()) - age), "user": json.dumps({"id": user_id}), "query_id": "q"}
    check = "\n".join(f"{k}={v}" for k, v in sorted(data.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    data["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(data)


def test_init_data_check():
    assert miniapp.check_init_data(sign(42), TOKEN)["id"] == 42
    assert miniapp.check_init_data(sign(42, token="other"), TOKEN) is None
    assert miniapp.check_init_data(sign(42, age=90000), TOKEN) is None
    assert miniapp.check_init_data("", TOKEN) is None


def test_api_owner_only(monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_BOT_TOKEN", TOKEN)

    async def run():
        st, sc = State(), FakeScanner()
        st.owner = 42
        await sc.scan(st)

        async def do_scan(progress=None):
            async with sc.lock:
                return await sc.scan(st, progress=progress)

        w = web.Application()
        miniapp.routes(w, st, sc, do_scan)
        async with TestClient(TestServer(w)) as c:
            assert (await c.get("/api/data")).status == 403
            assert (await c.get("/api/data", headers={"X-Init-Data": sign(7)})).status == 403
            r = await c.get("/api/data", headers={"X-Init-Data": sign(42)})
            j = await r.json()
            assert j["ok"] and j["deals"] and j["deals"][0]["legs"]
            r = await c.post("/api/bank", json={"bank": 25000}, headers={"X-Init-Data": sign(42)})
            assert (await r.json())["bank"] == 25000 and st["bank"] == 25000
            assert (await c.get("/app")).status == 200
            hdr = {"X-Init-Data": sign(42)}
            assert (await c.post("/api/scan", json={})).status == 403
            assert (await c.get("/api/relay-setup")).status == 403
            assert (await c.post("/api/clear", json={})).status == 403
            assert (await c.post("/api/bets", json={"num": 1})).status == 403
            assert (await c.post("/api/bets/settle", json={"id": "x", "result": 0})).status == 403
            n = j["deals"][0]["num"]
            jb = await (await c.post("/api/bets", json={"num": n}, headers=hdr)).json()
            assert len(jb["bets"]) == 1 and jb["bets"][0]["status"] == "open"
            assert (await c.post("/api/bets", json={"num": n}, headers=hdr)).status == 409
            bid = jb["bets"][0]["id"]
            jb = await (await c.post("/api/bets/settle", json={"id": bid, "result": 0}, headers=hdr)).json()
            assert jb["bets"][0]["status"] == "settled" and jb["bets"][0]["profit"] is not None
            jb = await (await c.post("/api/bets/settle", json={"id": bid, "result": "delete"}, headers=hdr)).json()
            assert jb["bets"] == []
            rs = await (await c.get("/api/relay-setup", headers=hdr)).json()
            assert "relay.sh" in rs["cmd"] and "ARB_TOKEN=" in rs["cmd"]
            sh = await (await c.get("/relay.sh")).text()
            assert "remote_fetch.py --only Stake,SportyBet,Bet9ja,1xBet" in sh and "ARB_TOKEN" in sh
            j = await (await c.post("/api/scan", json={}, headers=hdr)).json()
            assert j["ok"] and f"{config.BRAND.lower()} scan" in j["lines"][0]["x"]
            for _ in range(100):
                j = await (await c.get("/api/scan/log?since=0", headers=hdr)).json()
                if j["finished"]:
                    break
                await asyncio.sleep(0.02)
            text = " ".join(x["x"] for x in j["lines"])
            assert j["finished"] and "GET  SportyBet" in text and "200  Stake" in text and "done in" in text

    asyncio.run(run())


def test_bet_snapshot_and_settle():
    from miniapp import bet_from_deal, settle_bet
    dj = {"title": "A vs B", "sport": "mma", "tournament": "UFC", "start": "2026-12-13T03:00:00+00:00",
          "total_ngn": 10000, "worst": 2000, "best": 2100,
          "legs": [{"book": "Stake", "pick": "B", "odds": 2.35, "currency": "USD", "stake": 3.71, "stake_ngn": 5135,
                    "payout_ngn": 12067, "boosted": True},
                   {"book": "SportyBet", "pick": "A", "odds": 2.48, "currency": "NGN", "stake": 4870,
                    "stake_ngn": 4870, "payout_ngn": 12078, "boosted": False}]}
    b = bet_from_deal(dj, now=1_800_000_000)
    assert b["status"] == "open" and len(b["legs"]) == 2 and b["total_ngn"] == 10000
    assert settle_bet(b, 1)["profit"] == 2078 and b["status"] == "settled" and b["won"] == 1
    assert settle_bet(b, "void")["profit"] == 0
    assert settle_bet(b, "open")["profit"] is None


def test_page_is_branded_and_bookies_only():
    html = miniapp.page_html()
    assert "__BRAND" not in html and config.BRAND in html and "Arb Scout" not in html
    for gone in ('data-f="crypto"', "NFT floor", "P2P spread", "Exchange spread", "Nigerian", "Crypto<"):
        assert gone not in html


def test_preview_endpoint_reveals_no_live_details(monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_BOT_TOKEN", TOKEN)

    async def run():
        st, sc = State(), FakeScanner()
        st.owner = 42
        await sc.scan(st)
        import plays
        for d in sc.deals:
            plays.publish(st, d, sc)
        w = web.Application()
        miniapp.routes(w, st, sc, None, get_username=lambda: "ArbixBot")
        c = TestClient(TestServer(w))
        await c.start_server()
        try:
            r = await c.get("/api/preview", headers={"X-Init-Data": sign(7)})
            return await r.json(), sc
        finally:
            await c.close()
    j, sc = asyncio.run(run())
    assert j["ok"] and j["example"] and len(j["steps"]) == 3 and "start=ref_" in j["ref"]["link"] and not j["ref"]["link"].endswith("ref_7")
    assert all(set(x) == {"sport"} for x in j["locked"]) and len(j["locked"]) >= 1
    live_titles = {d.title for d in sc.deals}
    assert j["example"]["title"] not in live_titles


def test_stars_checkout_in_mini_app(monkeypatch):
    """Preview shows Stars plans only (no USDT); terms must be accepted before an invoice link is made."""
    monkeypatch.setattr(config, "TELEGRAM_BOT_TOKEN", TOKEN)
    links = []

    async def invoice_link(uid, plan):
        links.append((uid, plan))
        return "https://t.me/$inv"

    async def run():
        st, sc = State(), FakeScanner()
        st.owner = 42
        st["pay_addr"] = "0x" + "ab" * 20
        w = web.Application()
        miniapp.routes(w, st, sc, None, get_username=lambda: "ArbixBot", invoice_link=invoice_link)
        c = TestClient(TestServer(w))
        await c.start_server()
        try:
            h = {"X-Init-Data": sign(7)}
            j = await (await c.get("/api/preview", headers=h)).json()
            blob = json.dumps(j["pay"])
            assert j["pay"]["method"] == "stars" and "USDT" not in blob and "BEP20" not in blob and "0xab" not in blob
            assert [p["price"] for p in j["pay"]["plans"]] == ["540", "1,000"] and j["pay"]["plans"][1]["list"] == "2,160"
            assert j["pay"]["accepted"] is False and "Stars" in j["price"]
            r = await c.post("/api/stars/invoice", json={"plan": "monthly"}, headers=h)
            assert r.status == 409 and not links                       # terms first
            assert (await c.post("/api/stars/terms", json={"accept": True}, headers=h)).status == 200
            assert (await c.post("/api/stars/invoice", json={"plan": "weekly"}, headers=h)).status == 400
            r = await c.post("/api/stars/invoice", json={"plan": "monthly"}, headers=h)
            assert r.status == 200 and (await r.json())["link"].startswith("https://t.me/") and links == [(7, "monthly")]
            assert (await c.post("/api/stars/invoice", json={"plan": "monthly"})).status == 403
            assert (await (await c.get("/api/preview", headers=h)).json())["pay"]["accepted"] is True
        finally:
            await c.close()
    asyncio.run(run())
    page = open(miniapp.PAGE if hasattr(miniapp, "PAGE") else "webapp/index.html").read()
    assert "openInvoice" in page and "/api/stars/invoice" in page


def test_admin_button_opens_admin_tab_via_query(monkeypatch):
    import admin
    monkeypatch.setattr(config, "PUBLIC_URL", "https://x.example")
    assert admin.app_url("admin") == "https://x.example/app?tab=admin" and "#" not in admin.app_url("admin")
    assert admin.app_url() == "https://x.example/app"
    html = miniapp.page_html()
    assert 'URLSearchParams(location.search).get("tab")' in html and 'location.hash' in html
    assert 'api("/api/admin?ui=1")' in html                       # the panel arrives only in that owner answer
    assert 'TAB === "admin"' in miniapp.admin_ui()["js"]


def test_admin_api_is_owner_only(monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_BOT_TOKEN", TOKEN)

    async def run():
        st, sc = State(), FakeScanner()
        st.owner = 42
        await sc.scan(st)

        async def do_scan(progress=None):
            return {}

        w = web.Application()
        miniapp.routes(w, st, sc, do_scan)
        async with TestClient(TestServer(w)) as c:
            assert (await c.get("/api/admin")).status == 403
            assert (await c.get("/api/admin", headers={"X-Init-Data": sign(7)})).status == 403
            j = await (await c.get("/api/admin", headers={"X-Init-Data": sign(42)})).json()
            assert j["ok"] and j["admin"] and j["min"] == float(st["min"]) and "members" in j and "review" in j
            assert (await c.get("/app?tab=admin")).status == 200
    asyncio.run(run())
