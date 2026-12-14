"""Owner admin operations shared by the bot (/admin buttons and commands) and the Mini App admin panel.

Every state-changing owner action lives here once, so the bot and the app can't drift apart. Each operation
records itself in the admin log (state["admin_log"], last MAX_LOG) with where it came from ("bot" or "app").
Warnings and errors from the whole process are also kept in memory (last MAX_ERR) for the Logs section.

Callers check the role first (bot: is_owner on the chat; app: Telegram initData hash + owner id)."""
from __future__ import annotations

import collections
import logging
import re
import time

import fmt
import pay
import plays
import refs
import stars
import subs

log = logging.getLogger("adminops")
MAX_LOG = 100
MAX_ERR = 50
BROADCAST_MAX = 3500
AUDIENCES = ("active", "all")
_ERRORS: collections.deque = collections.deque(maxlen=MAX_ERR)


_SECRET = re.compile(r"\d{6,}:[A-Za-z0-9_-]{25,}|(?i:(?:key|token|apikey|secret)=)[^&\s]+|[A-Za-z0-9_-]{28,}")


def redact(text: str) -> str:
    """Hide anything token-shaped (bot tokens, ?key=..., long API keys in RPC URLs) before it is shown."""
    return _SECRET.sub("[hidden]", str(text))


class _Ring(logging.Handler):
    """Keeps the last warnings/errors in memory, token-shaped strings hidden."""

    def emit(self, rec):
        try:
            _ERRORS.append({"at": int(rec.created), "level": rec.levelname, "src": rec.name,
                            "msg": redact(rec.getMessage())[:240]})
        except Exception:  # noqa: BLE001
            pass


_ring = _Ring(level=logging.WARNING)
if not any(isinstance(h, _Ring) for h in logging.getLogger().handlers):
    logging.getLogger().addHandler(_ring)


def errors() -> list:
    return list(_ERRORS)[::-1]


# ---------- admin log ----------

def action_log(state) -> list:
    v = state.data.get("admin_log")
    if not isinstance(v, list):
        v = []
        state.data["admin_log"] = v
    return v


def record(state, src: str, action: str, detail: str = "", ok: bool = True, now: float | None = None):
    lg = action_log(state)
    lg.append({"at": int(now or time.time()), "src": src, "action": action, "detail": str(detail)[:200], "ok": ok})
    del lg[:-MAX_LOG]


def recent_actions(state, n: int = 50) -> list:
    return action_log(state)[-n:][::-1]


# ---------- settings ----------

def alerts_on(state) -> bool:
    return bool(state.data.get("alerts_on", True))


def set_alerts(state, on: bool, src="bot"):
    state.data["alerts_on"] = bool(on)
    record(state, src, "alerts", "on" if on else "off")


def set_min(state, v, src="bot") -> float:
    v = float(str(v).rstrip("%"))
    if not 0 <= v <= 50:
        raise ValueError("min margin must be 0 to 50")
    state["min"] = v
    record(state, src, "min margin", f"{v:g}%")
    return v


def set_bank(state, v, src="bot") -> float:
    v = float(v)
    if not 100 <= v <= 100_000_000:
        raise ValueError("bank must be 100 to 100,000,000")
    state["bank"] = v
    record(state, src, "bank", fmt.naira(v))
    return v


def toggle_book(state, name: str, src="bot") -> bool:
    """Switch a book on/off. Returns True when it is now on."""
    off = list(state.data.get("books_off") or [])
    now_on = name in off
    off = [x for x in off if x != name] if now_on else off + [name]
    state["books_off"] = off
    record(state, src, "book", f"{name} {'on' if now_on else 'off'}")
    return now_on


# ---------- members ----------

async def grant(bot, state, uid, days, src="bot", notify=True) -> float:
    try:
        uid, days = int(uid), float(days)
    except (TypeError, ValueError):
        raise ValueError("send user_id and days") from None
    if not 0 < days <= 366:
        raise ValueError("days must be 1 to 366")
    until = await subs.grant(state, uid, days)
    record(state, src, "grant", f"{uid} +{days:g} d, until {subs.until_text(until)}")
    if notify and bot is not None:
        try:
            await bot.send_message(uid, f"<b>You're in.</b> Access until <b>{subs.until_text(until)}</b>. "
                                        "Tap /deals anytime; new deals arrive here automatically.", **subs.HTML)
        except Exception as e:  # noqa: BLE001
            log.warning("grant notify failed: %s", type(e).__name__)
    return until


def revoke(state, uid, src="bot"):
    s = subs.subs(state).get(str(uid).strip())
    if not s:
        raise ValueError("unknown user")
    s["until"] = 0
    s["pending"] = 0
    record(state, src, "revoke", str(uid))
    return s


async def refund(bot, state, charge_id: str, src="bot") -> dict:
    try:
        e = await subs.refund(bot, state, charge_id)
    except Exception as ex:
        record(state, src, "refund", f"{charge_id}: {str(ex)[:120]}", ok=False)
        raise
    record(state, src, "refund", f"{charge_id} · {e['amount']} Stars · user {e['chat']}")
    return e


# ---------- pricing ----------

def set_price(state, plan: str, v, src="bot"):
    stars.set_price(state, plan, v)
    record(state, src, "price", f"{plan} {stars.plans(state)[plan]['price']} Stars")


def set_promo(state, plan: str, v, src="bot"):
    stars.set_promo(state, plan, v)
    record(state, src, "promo", f"{plan} {v if v is not None else 'off'}")


def promo_off(state, src="bot"):
    for k in stars.PLAN_ORDER:
        stars.set_promo(state, k, None)
    record(state, src, "promo", "all off")


def set_loyalty(state, v, src="bot"):
    stars.set_loyalty(state, v)
    state.data["loyalty"] = dict(pay.loyalty(state), on=stars.loyalty_off(state) > 0)
    record(state, src, "loyalty", f"{stars.loyalty_off(state)} Stars")


def set_loyalty_on(state, on: bool, src="bot"):
    state.data["loyalty"] = dict(pay.loyalty(state), on=bool(on))
    record(state, src, "loyalty", "on" if on else "off")


def set_usdt(state, on: bool, src="bot"):
    state.data["usdt_on"] = bool(on)
    record(state, src, "usdt checkout", "on" if on else "off")


# ---------- referrals ----------

async def withdrawal(bot, state, uid, what: str, src="bot"):
    """what: approve | paid | reject. Returns (request, balance). Tells the member like the bot buttons do."""
    sid = str(uid)
    if what == "approve":
        req = refs.approve(state, sid)
        bal = refs.balance(state, sid)
        msg = (f"<b>Withdrawal approved.</b> {fmt.naira(req['ngn'])} to {subs.esc(refs.details_text(req))} "
               "is on its way. You'll get a message here once it's sent.")
    elif what == "paid":
        req, bal = refs.mark_paid(state, sid)
        msg = (f"<b>Withdrawal paid.</b> {fmt.naira(req['ngn'])} was sent to {subs.esc(refs.details_text(req))}. "
               f"Balance now <b>{fmt.naira(bal)}</b>.")
    elif what == "reject":
        req, bal = refs.reject(state, sid), refs.balance(state, sid)
        msg = ("<b>Withdrawal not processed.</b> Your balance is unchanged. Check your payment details and request "
               "again, or message the admin.")
    else:
        raise ValueError("unknown action")
    record(state, src, f"withdrawal {what}", f"{sid} · {fmt.naira(req['ngn'])}")
    if bot is not None:
        from telegram import InlineKeyboardButton as B, InlineKeyboardMarkup as KB
        try:
            await bot.send_message(int(sid), msg, reply_markup=KB([[B("Refer & earn", callback_data="s:ref")]]),
                                   **subs.HTML)
        except Exception as e:  # noqa: BLE001
            log.warning("withdraw notify failed: %s", type(e).__name__)
    return req, bal


# ---------- review queue ----------

async def review(state, scanner, num, action: str, publish_hook=None, src="bot"):
    """Publish or skip a queued deal. Returns (deal, members_sent or None). Raises LookupError / ValueError."""
    d = next((x for x in scanner.deals if str(x.num) == str(num)), None)
    if d is None or action not in ("publish", "skip"):
        raise LookupError("deal not found")
    try:
        if action == "publish":
            plays.publish(state, d, scanner)
        else:
            plays.skip(state, d)
    except ValueError as e:
        record(state, src, action, f"#{d.num} {d.title}: {e}", ok=False)
        raise
    record(state, src, action, f"#{d.num} {d.title} {d.margin:+.2f}%")
    await state.save()
    sent = None
    if action == "publish" and publish_hook:
        try:
            sent = await publish_hook(d)
        except Exception as e:  # noqa: BLE001
            log.warning("publish push failed: %s", type(e).__name__)
    return d, sent


# ---------- broadcast ----------

def broadcast_targets(state, audience: str, now: float | None = None) -> list[str]:
    """Chat ids a broadcast goes to: 'active' members or 'all' users the bot knows. Never the owner."""
    if audience not in AUDIENCES:
        raise ValueError("audience must be active or all")
    now = now or time.time()
    own = str(state.owner) if state.owner is not None else None
    out = [k for k, v in subs.subs(state).items()
           if k != own and k.lstrip("-").isdigit() and (audience == "all" or float(v.get("until") or 0) > now)]
    return sorted(out)


def check_text(text: str) -> str:
    t = (text or "").strip()
    if not t:
        raise ValueError("write a message first")
    if len(t) > BROADCAST_MAX:
        raise ValueError(f"message is over {BROADCAST_MAX} characters")
    return t


async def broadcast(bot, state, text: str, audience: str, expected: int, src="app") -> dict:
    """Send only after the owner confirmed 'Send to N users': expected must equal the current N."""
    t = check_text(text)
    ids = broadcast_targets(state, audience)
    if int(expected) != len(ids):
        raise ValueError(f"the audience changed to {len(ids)} users; preview again")
    if bot is None:
        raise ValueError("the bot is not running")
    sent = failed = 0
    for k in ids:
        try:
            await bot.send_message(int(k), subs.esc(t), **subs.HTML)
            sent += 1
        except Exception as e:  # noqa: BLE001
            failed += 1
            log.warning("broadcast send failed: %s", type(e).__name__)
    record(state, src, "broadcast", f"{audience}: {sent} sent, {failed} failed · {t[:80]}", ok=failed == 0)
    return {"sent": sent, "failed": failed, "total": len(ids)}


# ---------- read models for the app ----------

def _plan_of(state, uid) -> str:
    ch = [v for v in stars.st(state)["charges"].values() if v.get("chat") == str(uid) and not v.get("refunded_at")]
    if ch:
        k = max(ch, key=lambda v: float(v.get("at") or 0)).get("plan")
        return stars.plans(state).get(k, {}).get("name", k or "")
    return ""


def _joined(state, uid, s: dict) -> int | None:
    cands = [s.get("joined"), s.get("terms_at")] + [v.get("at") for v in stars.st(state)["charges"].values()
                                                     if v.get("chat") == str(uid)]
    cands = [float(x) for x in cands if x]
    return int(min(cands)) if cands else None


def members_json(state, now: float | None = None) -> list[dict]:
    now = now or time.time()
    by = refs.refs(state)["by"]
    own = str(state.owner) if state.owner is not None else None
    out = []
    for k, v in subs.subs(state).items():
        if k == own:
            continue
        until = float(v.get("until") or 0)
        out.append({"id": k, "name": v.get("name") or "", "user": v.get("user") or "", "plan": _plan_of(state, k),
                    "until": int(until) if until else None, "active": until > now, "joined": _joined(state, k, v),
                    "referrer": by.get(k) or None, "payments": int(v.get("approvals") or 0),
                    "pending": bool(v.get("pending_tx"))})
    return sorted(out, key=lambda m: (not m["active"], -(m["until"] or 0)))


def payments_json(state, uid=None, n: int = 200) -> list[dict]:
    pl = stars.plans(state)
    out = []
    for cid, v in sorted(stars.st(state)["charges"].items(), key=lambda kv: -float(kv[1].get("at") or 0)):
        if uid is not None and v.get("chat") != str(uid):
            continue
        s = subs.subs(state).get(v.get("chat")) or {}
        out.append({"charge": cid, "user_id": v.get("chat"), "name": s.get("name") or "", "user": s.get("user") or "",
                    "plan": pl.get(v.get("plan"), {}).get("name", v.get("plan")), "stars": int(v.get("amount") or 0),
                    "days": v.get("days"), "at": int(v.get("at") or 0), "refunded": v.get("refunded_at")})
        if len(out) >= n:
            break
    return out


def usdt_json(state, uid=None) -> list[dict]:
    d = pay.p(state)
    rows = [{"tx": t, "user_id": v.get("chat"), "usdt": v.get("usdt"), "plan": v.get("plan"), "via": v.get("via"),
             "at": int(v.get("at") or 0)} for t, v in d["used"].items() if v.get("via") != "ignored"]
    rows += [{"tx": None, "user_id": v.get("chat"), "usdt": v.get("usdt"), "plan": v.get("plan"), "via": "manual",
              "at": int(v.get("at") or 0)} for v in d.get("manual") or []]
    if uid is not None:
        rows = [r for r in rows if str(r["user_id"]) == str(uid)]
    return sorted(rows, key=lambda r: -r["at"])[:100]


def overview(state, scanner, now: float | None = None) -> dict:
    now = now or time.time()
    allsubs = [(k, v) for k, v in subs.subs(state).items() if str(k) != str(state.owner)]
    act = sum(1 for _, v in allsubs if float(v.get("until") or 0) > now)
    exp = sum(1 for _, v in allsubs if 0 < float(v.get("until") or 0) <= now)
    ls = scanner.last_scan or {}
    ages = [round((now - float(v["at"])) / 60, 1) for v in getattr(scanner.relay, "data", {}).values()] \
        if getattr(scanner, "relay", None) is not None else []
    return {"members_active": act, "members_expired": exp, "users": len(allsubs),
            "revenue": {"today": stars.revenue(state, 1, now), "d7": stars.revenue(state, 7, now),
                        "d30": stars.revenue(state, 30, now)},
            "review": len([d for d in scanner.deals if d.kind in plays.SPORT_KINDS and plays.status(state, d) == "new"]),
            "suspects": len(getattr(scanner, "suspects", []) or []),
            "last_scan": {"at": ls.get("at"), "events": ls.get("events", 0), "prices": ls.get("prices", 0),
                          "deals": ls.get("deals", 0), "seconds": ls.get("seconds")},
            "relay_age_min": min(ages) if ages else None,
            "withdrawals": len(refs.refs(state)["wd"]), "unmatched": len(pay.p(state)["unm"])}


def referrals_json(state) -> dict:
    r = refs.refs(state)
    users = []
    for k, a in r["users"].items():
        s = subs.subs(state).get(k) or {}
        users.append({"id": k, "name": s.get("name") or "", "user": s.get("user") or "",
                      "count": int(a.get("count") or 0), "earned": float(a.get("earned") or 0),
                      "paid": float(a.get("paid") or 0), "balance": refs.balance(state, k)})
    wd = []
    for k, req in r["wd"].items():
        s = subs.subs(state).get(k) or {}
        wd.append({"id": k, "name": s.get("name") or "", "user": s.get("user") or "", "ngn": req.get("ngn"),
                   "usd": req.get("usd"), "method": req.get("method"), "details": refs.details_text(req),
                   "at": req.get("at"), "approved": req.get("approved_at"), "active": subs.active(state, k)})
    return {"users": sorted(users, key=lambda u: -u["balance"]), "withdrawals": sorted(wd, key=lambda w: w["at"] or 0),
            "owed": round(sum(u["balance"] for u in users if u["balance"] > 0), 2), "reward": refs.reward(),
            "min_withdraw": refs.min_withdraw(), "log": r["log"][-30:][::-1], "referred": len(r["by"])}


def pricing_json(state) -> dict:
    pl = stars.plans(state)
    ly = pay.loyalty(state)
    out = {"plans": [{"key": k, "name": pl[k]["name"], "days": pl[k]["days"], "price": int(pl[k]["price"]),
                      "promo": pl[k].get("promo"), "promo_active": stars.has_promo(pl[k]),
                      "charged": stars.base_price(pl[k])} for k in stars.PLAN_ORDER],
           "loyalty_on": bool(ly.get("on")), "loyalty": stars.loyalty_off(state), "loyalty_after": ly.get("after"),
           "promo_on": any(stars.has_promo(pl[k]) for k in stars.PLAN_ORDER), "usdt_on": stars.usdt_on(state)}
    if stars.usdt_on(state):
        out["usdt"] = {"address": pay.address(state), "plans": [{"key": k, "label": pay.plan_label(state, k, html=False)}
                                                                for k in pay.PLAN_ORDER]}
    return out


def sources_json(state, scanner, now: float | None = None) -> dict:
    now = now or time.time()
    bs = scanner.book_status() if hasattr(scanner, "book_status") else {
        b.name: {"status": "ok" if b.ok else "blocked", "events": b.events, "prices": 0, "detail": b.status}
        for b in scanner.books}
    off = set(state.data.get("books_off") or [])
    relay = getattr(scanner, "relay", None)
    rel = {k: round((now - float(v["at"])) / 60, 1) for k, v in getattr(relay, "data", {}).items()} if relay else {}
    errs = {k: str(v[1])[:160] for k, v in getattr(relay, "errors", {}).items()} if relay else {}
    return {"books": [dict(v, name=k, enabled=k not in off, relay_age_min=rel.get(k)) for k, v in bs.items()],
            "relay": rel, "relay_errors": errs,
            "stake_boosts": scanner.stake_boosts() if hasattr(scanner, "stake_boosts") else "n/a"}


def settings_json(state, scanner) -> dict:
    return {"min": float(state["min"]), "bank": float(state["bank"]), "fresh_min": plays.FRESH_S // 60,
            "alerts_on": alerts_on(state), "scanning": scanner.lock.locked(),
            "books": [{"name": b.name, "on": b.name not in set(state.data.get("books_off") or [])}
                      for b in scanner.books]}


def broadcast_json(state) -> dict:
    return {"active": len(broadcast_targets(state, "active")), "all": len(broadcast_targets(state, "all")),
            "max": BROADCAST_MAX}

