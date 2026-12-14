"""Entry point: aiohttp server (/health, POST /scan, /telegram webhook) + PTB application.
Webhook mode when PUBLIC_URL / RENDER_EXTERNAL_URL is set, else long polling (local use)."""
from __future__ import annotations

import time

import asyncio
import hashlib
import hmac
import json
import logging
import os
import signal

from aiohttp import web
from telegram import Update
from telegram.ext import Application
from telegram.request import HTTPXRequest

import bot
import config
import diag
import miniapp
import relay as relay_mod
from scanner import Scanner
from state import State

logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO)
for noisy in ("httpx", "urllib3"):
    logging.getLogger(noisy).setLevel(logging.WARNING)   # httpx logs URLs that contain the bot token
log = logging.getLogger("main")
WEBHOOK_PATH = "/telegram"


def secret_token() -> str:
    return hashlib.sha256(("arbwh:" + config.TELEGRAM_BOT_TOKEN).encode()).hexdigest()[:48]


def build_web(app: Application | None, state, scanner) -> web.Application:
    w = web.Application(client_max_size=16 * 1024 * 1024)   # /ingest carries relay payloads

    async def health(_r):
        return web.json_response({"ok": True, "brand": config.BRAND, "commit": os.environ.get("RENDER_GIT_COMMIT", "")[:12],
                                  "owner": state.owner is not None,
                                  "last_scan": scanner.last_scan.get("at"), "scanning": scanner.lock.locked()})

    async def scan(r):
        tok = r.headers.get("X-Scan-Token", "")
        if not config.SCAN_TOKEN or not hmac.compare_digest(tok, config.SCAN_TOKEN):
            return web.Response(status=403, text="forbidden")
        if scanner.lock.locked():
            return web.json_response({"ok": True, "status": "already scanning"})
        if app is None or state.owner is None:
            summary = await scanner.scan(state)
            return web.json_response({"ok": True, "note": "no owner yet; alerts not sent", **summary})
        summary = await bot.run_and_alert(app.bot, state, scanner)
        return web.json_response({"ok": True, **summary})

    def authed(r) -> bool:
        tok = r.headers.get("X-Scan-Token", "") or r.query.get("token", "")
        return bool(config.SCAN_TOKEN) and hmac.compare_digest(tok, config.SCAN_TOKEN)

    async def diag_h(r):
        if not authed(r):
            return web.Response(status=403, text="forbidden")
        now = __import__("time").time()
        out = {"state_backend": getattr(state, "backend", "?"),
               "settings": {k: state.data.get(k) for k in ("bank", "min", "cbank", "crypto", "nft")},
               "state_msg_id": state.data.get("pin_id"),
               "relay": {k: {"age_min": round((now - v["at"]) / 60, 1), "calls": len(v["calls"])}
                         for k, v in scanner.relay.data.items()},
               "books": {b.name: b.status for b in scanner.books},
               "book_status": scanner.book_status(),
               "suspect": scanner.suspects,
               "stake_boosts": scanner.stake_boosts(),
               "queue": [{"num": d.num, "title": d.title, "margin": round(float(d.margin), 2),
                          "status": __import__("plays").status(state, d)} for d in scanner.deals
                         if d.kind in ("sport", "boost")][:30],
               "other": {k: v.get("status") for k, v in scanner.other_status.items()},
               "last_scan": scanner.last_scan}
        if app is not None and state.owner is not None:
            try:
                pm = (await app.bot.get_chat(state.owner)).pinned_message
                out["pinned_state_message"] = bool(pm and (pm.text or "").startswith("#arbscout-state"))
            except Exception as e:  # noqa: BLE001
                out["pinned_state_message"] = f"unknown ({type(e).__name__})"
        dump = r.query.get("dump", "")
        if dump in scanner.relay.data:
            out["dump"] = json.dumps(scanner.relay.data[dump]["calls"][:2])[:6000]
        if r.query.get("probe", "1") != "0":
            out["probes"] = await diag.run(r.query.get("only", ""))
        return web.json_response(out)

    async def ingest(r):
        if not authed(r):
            return web.Response(status=403, text="forbidden")
        try:
            d = relay_mod.parse_ingest(await r.read(), r.headers.get("X-Encoding", ""))
        except Exception as e:  # noqa: BLE001
            return web.json_response({"ok": False, "error": f"bad payload: {type(e).__name__}"}, status=400)
        stored = {}
        for name, e in d["sources"].items():
            try:
                ok = scanner.relay.put(name, float(e["at"]), e["calls"])
            except (KeyError, TypeError, ValueError):
                ok = False
            stored[name] = len(e.get("calls") or []) if ok else 0
            if ok:
                try:
                    await scanner.relay.persist(name)
                except Exception as ex:  # noqa: BLE001
                    log.warning("relay persist failed: %s", type(ex).__name__)
        errs = d.get("errors") if isinstance(d.get("errors"), dict) else {}
        for name, line in errs.items():
            scanner.relay.errors[str(name)] = (float(d.get("at") or time.time()), str(line)[:400])
        log.info("ingest: %s errors: %s", stored, list(errs))
        return web.json_response({"ok": True, "stored": stored})

    async def app_scan(progress=None):
        if app is None or state.owner is None:
            return await scanner.scan(state, progress=progress)
        return await bot.run_and_alert(app.bot, state, scanner, progress=progress)

    def bot_username():
        if app is None:
            return ""
        try:
            return app.bot.username or ""
        except Exception:  # noqa: BLE001 - not initialised yet
            return ""

    async def publish_hook(deal):
        if app is None:
            return 0
        import subs
        return await subs.on_published(app.bot, state, scanner, deal)

    async def invoice_link(chat_id, plan):
        import subs
        return await subs.star_invoice_link(app.bot, state, chat_id, plan)

    miniapp.routes(w, state, scanner, app_scan, get_username=bot_username, publish_hook=publish_hook,
                   invoice_link=invoice_link if app is not None else None, bot=app.bot if app is not None else None)
    w.router.add_post("/ingest", ingest)
    w.router.add_get("/diag", diag_h)
    w.router.add_get("/health", health)
    w.router.add_get("/", health)
    w.router.add_post("/scan", scan)
    if app is not None and config.PUBLIC_URL:
        sec = secret_token()

        async def tg_hook(request):
            if not hmac.compare_digest(request.headers.get("X-Telegram-Bot-Api-Secret-Token", ""), sec):
                return web.Response(status=403)
            try:
                data = await request.json()
            except Exception:  # noqa: BLE001
                return web.Response(status=400)
            await app.update_queue.put(Update.de_json(data, app.bot))
            return web.Response(text="ok")

        w.router.add_post(WEBHOOK_PATH, tg_hook)
    return w


async def run():
    if not config.TELEGRAM_BOT_TOKEN:
        raise SystemExit("TELEGRAM_BOT_TOKEN is not set")
    webhook = bool(config.PUBLIC_URL)
    req = HTTPXRequest(connect_timeout=20, read_timeout=30, write_timeout=30, pool_timeout=10)
    b = Application.builder().token(config.TELEGRAM_BOT_TOKEN).request(req).concurrent_updates(True)
    if webhook:
        b = b.updater(None)
    app = b.build()
    state = State()
    scanner = Scanner(relay_mod.RelayCache(store=state.store))
    app.bot_data.update(state=state, scanner=scanner)
    bot.register(app)

    runner = web.AppRunner(build_web(app, state, scanner))
    await runner.setup()
    port = config.PORT or 8080
    await web.TCPSite(runner, "0.0.0.0", port).start()
    log.info("http on :%s", port)

    for attempt in range(1, 9):
        try:
            await app.initialize()
            break
        except Exception as e:  # noqa: BLE001
            log.warning("telegram init failed (%s): %s", attempt, type(e).__name__)
            await asyncio.sleep(min(60, 5 * attempt))
    else:
        raise SystemExit("cannot reach Telegram")
    await state.load(app.bot)
    log.info("owner=%s", "set" if state.owner else "unclaimed")
    await bot.post_init(app)
    await app.start()
    if webhook:
        await app.bot.set_webhook(config.PUBLIC_URL + WEBHOOK_PATH, secret_token=secret_token(),
                                  allowed_updates=["message", "callback_query", "pre_checkout_query"])
        log.info("webhook mode")
    else:
        await app.bot.delete_webhook()
        await app.updater.start_polling(allowed_updates=["message", "callback_query", "pre_checkout_query"])
        log.info("polling mode")

    import subs as subs_mod
    wake = asyncio.Event()
    app.bot_data["pay_wake"] = wake
    pay_task = asyncio.create_task(subs_mod.payments_loop(app.bot, state, wake))

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for s in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(s, stop.set)
        except NotImplementedError:
            pass
    await stop.wait()
    pay_task.cancel()
    if not webhook:
        await app.updater.stop()
    await app.stop()
    await runner.cleanup()
    await app.shutdown()


if __name__ == "__main__":
    asyncio.run(run())
