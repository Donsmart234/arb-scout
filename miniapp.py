"""Telegram Mini App: GET /app (page) + JSON API, owner-only via Telegram initData (HMAC, per Telegram docs)."""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qsl

from aiohttp import web

import asyncio

import config
import fmt
import plays
import results
import slips
from progress import ScanLog

RELAY_SH = Path(__file__).resolve().parent / "scripts" / "phone_relay.sh"

log = logging.getLogger("miniapp")
PAGE = Path(__file__).parent / "webapp" / "index.html"
MAX_AGE = 24 * 3600
SPORT_KINDS = ("sport", "boost")   # sportsbooks only: crypto/NFT kinds never reach the app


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


def page_html() -> str:
    """The app page with the brand filled in (BRAND env, default Arbix)."""
    from html import escape
    return PAGE.read_text(encoding="utf-8").replace("__BRAND_LOWER__", escape(config.BRAND.lower())).replace(
        "__BRAND__", escape(config.BRAND))


def deal_json(d, bank: float, fx: float, fx_live: bool) -> dict:
    out = {"num": d.num, "kind": d.kind, "title": d.title, "margin": round(d.margin, 2),
           "start": d.start_utc.isoformat() if d.start_utc else None}
    if d.kind in ("sport", "boost"):
        sp = fmt.sport_split(d, bank, fx)
        pairs = sorted(zip(d.legs, sp.legs), key=lambda p: not p[0].rec.boosted)
        out.update(
            icon=fmt.SPORT_ICON.get(d.data.get("sport"), "🏟"),
            sport=d.data.get("sport", ""), home=d.legs[0].rec.home if d.legs else "",
            away=d.legs[0].rec.away if d.legs else "", tournament=d.legs[0].rec.tournament if d.legs else "",
            total_ngn=round(sp.total_ngn), worst=round(sp.worst_profit_ngn), best=round(sp.best_profit_ngn),
            worst_pct=round(sp.worst_pct, 2), scaled=sp.scaled,
            legs=[{"book": lg.rec.book, "pick": lg.rec.label(), "odds": lg.rec.odds, "orig_odds": lg.rec.orig_odds,
                   "boosted": lg.rec.boosted, "max": lg.rec.boost_max_stake, "currency": lg.rec.currency,
                   "stake": s.stake, "stake_ngn": round(s.stake_ngn), "payout_ngn": round(s.payout_ngn),
                   "capped": s.capped, "url": lg.rec.url, "note": lg.rec.note,
                   "market": lg.rec.market, "outcome": lg.rec.outcome, "line": lg.rec.line} for lg, s in pairs])
    return out


MAX_BETS = 300


def bet_from_deal(dj: dict, now: float | None = None) -> dict:
    """Snapshot of a sports deal the owner says they placed (stakes as the app suggested them)."""
    now = now or time.time()
    return {"id": hashlib.sha1(f"{dj['title']}|{dj.get('start')}|{now}".encode()).hexdigest()[:10],
            "at": datetime.fromtimestamp(now, timezone.utc).isoformat(), "title": dj["title"],
            "sport": dj.get("sport", ""), "tournament": dj.get("tournament", ""), "start": dj.get("start"),
            "home": dj.get("home", ""), "away": dj.get("away", ""),
            "legs": [{"book": lg["book"], "pick": lg["pick"], "odds": lg["odds"], "currency": lg["currency"],
                      "stake": lg["stake"], "stake_ngn": lg["stake_ngn"], "payout_ngn": lg["payout_ngn"],
                      "boosted": lg["boosted"], "market": lg.get("market"), "outcome": lg.get("outcome"),
                      "line": lg.get("line")} for lg in dj["legs"]],
            "total_ngn": dj["total_ngn"], "worst": dj["worst"], "best": dj["best"],
            "status": "open", "won": None, "profit": None}


def settle_bet(bet: dict, result) -> dict:
    """result: index of the winning leg, 'void' (all stakes back) or 'open' (undo)."""
    if result == "open":
        bet.update(status="open", won=None, profit=None, manual=True)
    elif result == "void":
        bet.update(status="void", won=None, profit=0)
    else:
        i = int(result)
        if not 0 <= i < len(bet["legs"]):
            raise ValueError("bad leg")
        bet.update(status="settled", won=i, profit=round(bet["legs"][i]["payout_ngn"] - bet["total_ngn"]))
    return bet


def routes(w: web.Application, state, scanner, run_scan, get_username=None, publish_hook=None, invoice_link=None):
    """run_scan(progress): coroutine running a full scan + alerts with a ScanLog, returns summary dict."""
    cur = {"log": None, "task": None}

    def owner(r):
        user = check_init_data(r.headers.get("X-Init-Data", ""), config.TELEGRAM_BOT_TOKEN)
        return bool(user and state.owner is not None and int(user.get("id", 0)) == int(state.owner))

    def payload():
        fx, live = scanner.fx
        bank = float(state["bank"])
        far = datetime.max.replace(tzinfo=timezone.utc)
        deals = sorted((d for d in scanner.deals if d.kind in SPORT_KINDS), key=lambda d: (d.start_utc or far, -d.margin))
        return {"ok": True, "bank": bank, "fx": round(fx, 2), "fx_live": live,
                "last_scan": scanner.last_scan.get("at"), "scanning": scanner.lock.locked(),
                "books": [{"name": b.name, "ok": b.ok, "status": b.status, "events": b.events} for b in scanner.books],
                "deals": [dict(deal_json(d, bank, fx, live), review=plays.status(state, d),
                               fresh=plays.fresh(d, scanner)) for d in deals],
                "bets": list(state.data.get("bets") or [])}

    async def page(_r):
        return web.Response(text=page_html(), content_type="text/html", headers={"Cache-Control": "no-store"})

    chk = {"at": 0.0}

    async def auto_settle(force: bool = False) -> int:
        """Settle finished matches from ESPN scores. Throttled to once every 10 min."""
        bets = [b for b in (state.data.get("bets") or []) if not b.get("manual")]
        now = datetime.now(timezone.utc)
        if not any(results.due(b, now) for b in bets) or (not force and time.time() - chk["at"] < 600):
            return 0
        chk["at"] = time.time()
        try:
            n = await asyncio.wait_for(results.settle_open(bets, settle_bet, now), timeout=20)
        except Exception as e:  # noqa: BLE001
            log.warning("auto settle failed: %s", type(e).__name__)
            return 0
        if n:
            state["bets"] = list(state.data.get("bets") or [])
            await state.save()
        return n

    async def settle_loop(_app):
        async def loop():
            while True:
                await asyncio.sleep(1800)
                await auto_settle(force=True)
        chk["task"] = asyncio.create_task(loop())

    w.on_startup.append(settle_loop)

    async def data(r):
        if not owner(r):
            return web.json_response({"ok": False, "error": "private"}, status=403)
        await auto_settle()
        return web.json_response(payload())

    async def admin_h(r):
        """Admin view of the Mini App (opened from /admin with ?tab=admin): owner only, checked on the server."""
        if not owner(r):
            return web.json_response({"ok": False, "error": "private"}, status=403)
        import admin
        on = [b for b in scanner.books if b.ok]
        return web.json_response({"ok": True, "admin": True, **admin.summary(state, scanner),
                                  "min": float(state["min"]), "bank": float(state["bank"]),
                                  "books_on": len(on), "books_total": len(scanner.books),
                                  "last_scan": scanner.last_scan.get("at")})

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

    async def bet_add(r):
        if not owner(r):
            return web.json_response({"ok": False, "error": "private"}, status=403)
        try:
            num = int((await r.json()).get("num"))
        except (ValueError, TypeError, json.JSONDecodeError):
            return web.json_response({"ok": False, "error": "bad deal"}, status=400)
        fx, live = scanner.fx
        d = next((x for x in scanner.deals if x.num == num), None)
        if d is None or d.kind not in ("sport", "boost"):
            return web.json_response({"ok": False, "error": "deal not found"}, status=404)
        dj = deal_json(d, float(state["bank"]), fx, live)
        bets = list(state.data.get("bets") or [])
        if any(b["title"] == dj["title"] and b.get("start") == dj.get("start") and b["status"] == "open" for b in bets):
            return web.json_response({"ok": False, "error": "already recorded"}, status=409)
        bets.insert(0, bet_from_deal(dj))
        state["bets"] = bets[:MAX_BETS]
        await state.save()
        return web.json_response(payload())

    async def bet_settle(r):
        if not owner(r):
            return web.json_response({"ok": False, "error": "private"}, status=403)
        try:
            body = await r.json()
            bid, res = str(body.get("id")), body.get("result")
        except (ValueError, TypeError, json.JSONDecodeError):
            return web.json_response({"ok": False, "error": "bad request"}, status=400)
        bets = list(state.data.get("bets") or [])
        b = next((x for x in bets if x["id"] == bid), None)
        if b is None:
            return web.json_response({"ok": False, "error": "bet not found"}, status=404)
        try:
            if res == "delete":
                bets.remove(b)
            else:
                settle_bet(b, res)
        except (ValueError, TypeError):
            return web.json_response({"ok": False, "error": "bad result"}, status=400)
        state["bets"] = bets
        await state.save()
        return web.json_response(payload())

    async def bet_import(r):
        """Admin: add a bet the owner placed outside the app (from her slips). Needs the scan token."""
        tok = r.headers.get("X-Scan-Token", "")
        if not config.SCAN_TOKEN or not hmac.compare_digest(tok, config.SCAN_TOKEN):
            return web.json_response({"ok": False, "error": "unauthorized"}, status=401)
        try:
            b = await r.json()
            assert isinstance(b, dict) and b.get("id") and b.get("legs") and b.get("total_ngn")
        except Exception:  # noqa: BLE001
            return web.json_response({"ok": False, "error": "bad bet"}, status=400)
        bets = [x for x in (state.data.get("bets") or []) if x.get("id") != b["id"]]
        bets.append(b)
        state["bets"] = bets
        await state.save()
        return web.json_response({"ok": True, "bets": len(bets)})

    async def bet_slips(r):
        """Owner uploads slip screenshots; Gemini reads them and the bet goes into Recap."""
        if not owner(r):
            return web.json_response({"ok": False, "error": "private"}, status=403)
        try:
            imgs = (await r.json()).get("images") or []
            imgs = [(str(i.get("mime") or "image/jpeg"), str(i["data"])) for i in imgs[:4]]
            assert imgs
        except Exception:  # noqa: BLE001
            return web.json_response({"ok": False, "error": "no images"}, status=400)
        try:
            got = await slips.read(imgs)
            if not got:
                return web.json_response({"ok": False, "error": "no bet slip found in the picture"}, status=422)
            new = slips.build_bets(got, scanner.fx[0])
        except Exception as e:  # noqa: BLE001
            log.warning("slip read failed: %s", e)
            return web.json_response({"ok": False, "error": str(e)[:120]}, status=422)
        bets = list(state.data.get("bets") or []) + new
        state["bets"] = bets
        await state.save()
        out = payload()
        out["added"] = len(new)
        return web.json_response(out)

    def pay_info(uid=None):
        import stars
        import subs
        if not stars.usdt_on(state):
            sub = subs.subs(state).get(str(uid)) if uid else None
            return {"method": "stars", "plans": stars.plans_json(state, sub), "terms": stars.TERMS_PLAIN,
                    "accepted": stars.accepted(sub), "can_pay": bool(uid and invoice_link)}
        return usdt_info()

    def usdt_info():
        import pay
        out = []
        for k in pay.PLAN_ORDER:
            pl = pay.plans(state)[k]
            promo = bool(pl.get("promo") and float(pl["promo"]) < float(pl["price"]))
            out.append({"key": k, "name": pl["name"], "days": pl["days"], "price": pay.usdt(pay.base_price(pl)),
                        "list": pay.usdt(float(pl["price"])) if promo else None, "promo": promo,
                        "best": bool(pl.get("best")), "per": "month" if k == "monthly" else "2 weeks"})
        return {"method": "usdt", "address": pay.address(state), "network": "BEP20 / BSC", "coin": "USDT", "plans": out,
                "warning": "BEP20 / BSC network only. Sending USDT on any other network, or another coin, loses "
                           "the funds."}

    async def preview_h(r):
        """Non-member 'How it works' view. Any Telegram user; only sports of live plays leave the server."""
        import members
        import preview
        import refs
        import subs
        user = check_init_data(r.headers.get("X-Init-Data", ""), config.TELEGRAM_BOT_TOKEN) or {}
        uid = user.get("id")
        uname = ""
        try:
            uname = (get_username() if get_username else "") or ""
        except Exception:  # noqa: BLE001
            uname = ""
        code = ""
        if uid:
            new = str(uid) not in refs.refs(state)["code_of"]
            code = refs.code_for(state, uid)
            if new:
                await state.save()
        return web.json_response({
            "ok": True, "brand": config.BRAND, "member": bool(uid and subs.active(state, uid)),
            "steps": [{"title": t, "text": d} for t, d in preview.steps()],
            "example": preview.example(state), "locked": preview.locked(state, scanner),
            "price": subs.price(state), "bot": uname.lstrip("@"),
            "pay": pay_info(uid),
            "stats": members.stats(state, uid) if uid and subs.active(state, uid) else None,
            "ref": {"pitch": refs.pitch(), "link": refs.link(uname, code) if code else ""},
            "pitch": subs.PITCH.format(brand=config.BRAND),
            "risk": subs.RISK_PLAIN.format(brand=config.BRAND)})

    async def review(r):
        """Owner publishes a deal to members, or skips it."""
        if not owner(r):
            return web.json_response({"ok": False, "error": "private"}, status=403)
        try:
            body = await r.json()
            num, action = int(body.get("num")), str(body.get("action"))
        except (ValueError, TypeError, json.JSONDecodeError):
            return web.json_response({"ok": False, "error": "bad request"}, status=400)
        d = next((x for x in scanner.deals if x.num == num), None)
        if d is None or action not in ("publish", "skip"):
            return web.json_response({"ok": False, "error": "deal not found"}, status=404)
        try:
            if action == "publish":
                plays.publish(state, d, scanner)
            else:
                plays.skip(state, d)
        except ValueError as e:
            return web.json_response({"ok": False, "error": str(e)}, status=409)
        await state.save()
        out = payload()
        if action == "publish" and publish_hook:
            try:
                out["sent"] = await publish_hook(d)
            except Exception as e:  # noqa: BLE001
                log.warning("publish push failed: %s", type(e).__name__)
        return web.json_response(out)

    async def stars_terms(r):
        """A Telegram user accepts the membership terms (needed before the first Stars purchase)."""
        import stars
        import subs
        user = check_init_data(r.headers.get("X-Init-Data", ""), config.TELEGRAM_BOT_TOKEN) or {}
        if not user.get("id"):
            return web.json_response({"ok": False, "error": "open this from Telegram"}, status=403)
        stars.accept(subs.rec(state, user["id"]))
        await state.save()
        return web.json_response({"ok": True, "accepted": True})

    async def stars_invoice(r):
        """Invoice link for WebApp.openInvoice. Days are granted only on successful_payment in the bot."""
        import stars
        import subs
        user = check_init_data(r.headers.get("X-Init-Data", ""), config.TELEGRAM_BOT_TOKEN) or {}
        uid = user.get("id")
        if not uid:
            return web.json_response({"ok": False, "error": "open this from Telegram"}, status=403)
        if stars.usdt_on(state) or invoice_link is None:
            return web.json_response({"ok": False, "error": "Stars checkout is not available"}, status=409)
        try:
            plan = str((await r.json()).get("plan"))
        except (ValueError, TypeError, json.JSONDecodeError):
            return web.json_response({"ok": False, "error": "bad request"}, status=400)
        if plan not in stars.DEFAULT_PLANS:
            return web.json_response({"ok": False, "error": "unknown plan"}, status=400)
        if not stars.accepted(subs.subs(state).get(str(uid))):
            return web.json_response({"ok": False, "error": "accept the terms first"}, status=409)
        try:
            link = await invoice_link(int(uid), plan)
        except Exception as e:  # noqa: BLE001
            log.warning("invoice link failed: %s", type(e).__name__)
            return web.json_response({"ok": False, "error": "could not open the payment"}, status=502)
        return web.json_response({"ok": True, "link": link})

    w.router.add_post("/api/stars/terms", stars_terms)
    w.router.add_post("/api/stars/invoice", stars_invoice)
    w.router.add_post("/api/review", review)
    w.router.add_get("/api/admin", admin_h)
    w.router.add_get("/api/preview", preview_h)
    w.router.add_post("/api/bets/slips", bet_slips)
    w.router.add_post("/api/bets/import", bet_import)
    w.router.add_post("/api/bets", bet_add)
    w.router.add_post("/api/bets/settle", bet_settle)
    w.router.add_post("/api/clear", clear)
    w.router.add_get("/relay.sh", relay_sh)
    w.router.add_get("/api/relay-setup", relay_setup)
    w.router.add_get("/app", page)
    w.router.add_get("/api/data", data)
    w.router.add_post("/api/bank", set_bank)
    w.router.add_post("/api/scan", scan)
    w.router.add_get("/api/scan/log", scan_log)
