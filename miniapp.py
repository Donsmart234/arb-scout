"""Telegram Mini App: GET /app (page) + JSON API, owner-only via Telegram initData (HMAC, per Telegram docs)."""
from __future__ import annotations

import hashlib
import hmac
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qsl

from aiohttp import web

import asyncio

import config
import fmt
from progress import ScanLog

RELAY_SH = Path(__file__).resolve().parent / "scripts" / "phone_relay.sh"

PAGE = Path(__file__).parent / "webapp" / "index.html"
MAX_AGE = 24 * 3600


def check_init_data(init_data: str, token: str, now: float | None = None) -> dict | None:
    """Return the Telegram user dict if initData is genuine and fresh, else None."""
    if not init_data or not token:
        return None
    pairs = dict(parse_qsl(init_data, keep_blank_values=True))
    got = pairs.pop("hash", "")
    if not got:
        return None
    check = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    want = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(want, got):
        return None
    try:
        if (now or time.time()) - int(pairs.get("auth_date", "0")) > MAX_AGE:
            return None
        return json.loads(pairs.get("user", "{}"))
    except (ValueError, TypeError):
        return None


def deal_json(d, bank: float, fx: float, fx_live: bool) -> dict:
    out = {"num": d.num, "kind": d.kind, "title": d.title, "margin": round(d.margin, 2),
           "start": d.start_utc.isoformat() if d.start_utc else None}
    if d.kind in ("sport", "boost"):
        sp = fmt.sport_split(d, bank, fx)
        pairs = sorted(zip(d.legs, sp.legs), key=lambda p: not p[0].rec.boosted)
        out.update(
            icon=fmt.SPORT_ICON.get(d.data.get("sport"), "🏟"),
            sport=d.data.get("sport", ""), tournament=d.legs[0].rec.tournament if d.legs else "",
            total_ngn=round(sp.total_ngn), worst=round(sp.worst_profit_ngn), best=round(sp.best_profit_ngn),
            worst_pct=round(sp.worst_pct, 2), scaled=sp.scaled,
            legs=[{"book": lg.rec.book, "pick": lg.rec.label(), "odds": lg.rec.odds, "orig_odds": lg.rec.orig_odds,
                   "boosted": lg.rec.boosted, "max": lg.rec.boost_max_stake, "currency": lg.rec.currency,
                   "stake": s.stake, "stake_ngn": round(s.stake_ngn), "payout_ngn": round(s.payout_ngn),
                   "capped": s.capped, "url": lg.rec.url, "note": lg.rec.note} for lg, s in pairs])
    else:
        out.update(icon={"cex": "💱", "p2p": "🇳🇬", "nft": "🖼"}.get(d.kind, "•"),
                   html=fmt.deal_text(d, bank, fx, fx_live))
    return out


def routes(w: web.Application, state, scanner, run_scan):
    """run_scan(progress): coroutine running a full scan + alerts with a ScanLog, returns summary dict."""
    cur = {"log": None, "task": None}

    def owner(r):
        user = check_init_data(r.headers.get("X-Init-Data", ""), config.TELEGRAM_BOT_TOKEN)
        return bool(user and state.owner is not None and int(user.get("id", 0)) == int(state.owner))

    def payload():
        fx, live = scanner.fx
        bank = float(state["bank"])
        far = datetime.max.replace(tzinfo=timezone.utc)
        deals = sorted(scanner.deals, key=lambda d: (d.start_utc or far, -d.margin))
        return {"ok": True, "bank": bank, "fx": round(fx, 2), "fx_live": live,
                "last_scan": scanner.last_scan.get("at"), "scanning": scanner.lock.locked(),
                "books": [{"name": b.name, "ok": b.ok, "status": b.status, "events": b.events} for b in scanner.books],
                "deals": [deal_json(d, bank, fx, live) for d in deals]}

    async def page(_r):
        return web.FileResponse(PAGE, headers={"Cache-Control": "no-store"})

    async def data(r):
        if not owner(r):
            return web.json_response({"ok": False, "error": "private"}, status=403)
        return web.json_response(payload())

    async def set_bank(r):
        if not owner(r):
            return web.json_response({"ok": False, "error": "private"}, status=403)
        try:
            v = float((await r.json()).get("bank"))
        except (ValueError, TypeError, json.JSONDecodeError):
            return web.json_response({"ok": False, "error": "bad amount"}, status=400)
        if not 100 <= v <= 100_000_000:
            return web.json_response({"ok": False, "error": "amount out of range"}, status=400)
        state["bank"] = v
        await state.save()
        return web.json_response(payload())

    async def _scan_job(slog):
        try:
            summary = await run_scan(slog)
            slog.finish(summary, sorted(scanner.deals, key=lambda d: -d.margin))
        except Exception as e:  # noqa: BLE001
            slog.finish(None, error=type(e).__name__)

    async def scan(r):
        if not owner(r):
            return web.json_response({"ok": False, "error": "private"}, status=403)
        log = cur["log"]
        if not (log and not log.finished) and not scanner.lock.locked():
            log = ScanLog(scanner.source_names(state))
            cur["log"] = log
            cur["task"] = asyncio.get_running_loop().create_task(_scan_job(log))
        elif log is None:
            return web.json_response({"ok": True, "busy": True, "lines": [], "finished": False, "next": 0})
        return web.json_response({"ok": True, "lines": log.lines, "finished": log.finished, "next": len(log.lines)})

    async def scan_log(r):
        if not owner(r):
            return web.json_response({"ok": False, "error": "private"}, status=403)
        log = cur["log"]
        if log is None:
            return web.json_response({"ok": True, "lines": [], "finished": True, "next": 0})
        try:
            since = max(0, int(r.query.get("since", "0")))
        except ValueError:
            since = 0
        return web.json_response({"ok": True, "lines": log.lines[since:], "finished": log.finished,
                                  "failed": log.failed, "next": len(log.lines)})

    async def relay_sh(_r):
        return web.FileResponse(RELAY_SH, headers={"Content-Type": "text/plain; charset=utf-8", "Cache-Control": "no-store"})

    async def relay_setup(r):
        if not owner(r):
            return web.json_response({"ok": False, "error": "private"}, status=403)
        base = config.PUBLIC_URL.rstrip("/") if getattr(config, "PUBLIC_URL", "") else f"{r.scheme}://{r.host}"
        if base.startswith("http://") and "onrender.com" in base:
            base = "https://" + base[7:]
        cmd = f"curl -fsSL {base}/relay.sh | ARB_URL={base} ARB_TOKEN={config.SCAN_TOKEN} bash"
        return web.json_response({"ok": True, "cmd": cmd})

    async def clear(r):
        if not owner(r):
            return web.json_response({"ok": False, "error": "private"}, status=403)
        if scanner.lock.locked():
            return web.json_response({"ok": False, "error": "scan running"}, status=409)
        scanner.deals = []
        scanner.last_scan = {}
        return web.json_response(payload())

    w.router.add_post("/api/clear", clear)
    w.router.add_get("/relay.sh", relay_sh)
    w.router.add_get("/api/relay-setup", relay_setup)
    w.router.add_get("/app", page)
    w.router.add_get("/api/data", data)
    w.router.add_post("/api/bank", set_bank)
    w.router.add_post("/api/scan", scan)
    w.router.add_get("/api/scan/log", scan_log)
