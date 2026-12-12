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
            rs = await (await c.get("/api/relay-setup", headers=hdr)).json()
            assert "relay.sh" in rs["cmd"] and "ARB_TOKEN=" in rs["cmd"]
            sh = await (await c.get("/relay.sh")).text()
            assert "remote_fetch.py --only Stake,SportyBet,Bet9ja,1xBet" in sh and "ARB_TOKEN" in sh
            j = await (await c.post("/api/scan", json={}, headers=hdr)).json()
            assert j["ok"] and "arbscout scan" in j["lines"][0]["x"]
            for _ in range(100):
                j = await (await c.get("/api/scan/log?since=0", headers=hdr)).json()
                if j["finished"]:
                    break
                await asyncio.sleep(0.02)
            text = " ".join(x["x"] for x in j["lines"])
            assert j["finished"] and "GET  SportyBet" in text and "200  Stake" in text and "done in" in text

    asyncio.run(run())
