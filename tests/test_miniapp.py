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

        async def do_scan():
            return await sc.scan(st)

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

    asyncio.run(run())
