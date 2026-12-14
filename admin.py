"""Owner-only admin panel in the bot: one message edited in place, a Back button on every sub-screen.

Callbacks start with "a:". bot.on_button routes them here and every handler re-checks the role on the server:
anyone who isn't the owner gets "Not allowed." and nothing changes. Value prompts (grant, address, prices...) wait
for the owner's next typed message (bot_data["admin_await"])."""
from __future__ import annotations

import time
from html import escape as esc

from telegram import InlineKeyboardButton as B, InlineKeyboardMarkup as KB, WebAppInfo

import adminops
import config
import fmt
import pay
import plays
import refs
import stars
import subs

HTML = subs.HTML
BACK = [B("Back", callback_data="a:home")]


def is_owner(state, chat_id) -> bool:
    return state.owner is not None and chat_id is not None and int(chat_id) == int(state.owner)


def app_url(tab: str = "") -> str:
    """Mini App link. The tab goes in the query string: Telegram replaces the URL hash with #tgWebAppData=...,
    so a #tab would be lost. The page still reads a #tab as a fallback."""
    if not config.PUBLIC_URL.startswith("https://"):
        return ""
    return f"{config.PUBLIC_URL}/app" + (f"?tab={tab}" if tab else "")


def pending_review(state, scanner) -> list:
    return [d for d in scanner.deals if d.kind in plays.SPORT_KINDS and plays.status(state, d) == "new"]


def summary(state, scanner) -> dict:
    """Owner dashboard numbers, shared by the /admin message and the Mini App Admin view."""
    now = time.time()
    return {"members": sum(1 for v in subs.subs(state).values() if float(v.get("until") or 0) > now),
            "review": len(pending_review(state, scanner)),
            "unmatched": len(pay.p(state)["unm"]),
            "withdrawals": len(refs.refs(state)["wd"]),
            "revenue_7d": stars.stars(stars.revenue(state, 7)),
            "revenue_7d_usdt": pay.usdt(subs.revenue(state, 7)) if stars.usdt_on(state) else None}


def home_view(state, scanner):
    sm = summary(state, scanner)
    act, rev, unm, wd = sm["members"], sm["review"], sm["unmatched"], sm["withdrawals"]
    text = (f"<b>{esc(config.BRAND)} · Admin</b>\n\n"
            f"Members active: <b>{act}</b> · Review queue: <b>{rev}</b>\n"
            f"Unmatched payments: <b>{unm}</b> · Withdrawals waiting: <b>{wd}</b>\n"
            f"Revenue 7 d: <b>{stars.stars(stars.revenue(state, 7))}</b>"
            + (f" · USDT {pay.usdt(subs.revenue(state, 7))}" if stars.usdt_on(state) else ""))
    rows = [[B("Scan now", callback_data="a:scan"), B(f"Review queue ({rev})", callback_data="a:rev")],
            [B("Subscribers", callback_data="a:subs"), B(f"Payments ({unm})", callback_data="a:pay")],
            [B("Pricing", callback_data="a:price"), B(f"Referrals ({wd})", callback_data="a:refs")],
            [B("Settings", callback_data="a:set"), B("Stats", callback_data="a:stats")],
            [B("Diagnostics", callback_data="a:diag")]]
    if app_url():
        rows.append([B("Open admin app", web_app=WebAppInfo(url=app_url("admin")))])
    return text, KB(rows)


def review_view(state, scanner):
    ds = pending_review(state, scanner)[:8]
    if not ds:
        return "<b>Review queue</b>\n\nNothing waiting. Run a scan to look for new plays.", KB([BACK])
    lines = ["<b>Review queue</b>", ""]
    rows = []
    for d in ds:
        fresh = "fresh" if plays.fresh(d, scanner) else "over 20 min old, re-check first"
        lines.append(f"#{d.num} · {esc(d.title)} · <b>{d.margin:+.2f}%</b> · {fresh}")
        rows.append([B(f"Publish #{d.num}", callback_data=f"pub:{d.num}"), B(f"Skip #{d.num}", callback_data=f"skip:{d.num}"),
                     B("Open", callback_data=f"deal:{d.num}")])
    rows.append(BACK)
    return "\n".join(lines), KB(rows)


def subs_view(state):
    now = time.time()
    rows_ = sorted(subs.subs(state).items(), key=lambda kv: -float(kv[1].get("until") or 0))
    act = [(k, v) for k, v in rows_ if float(v.get("until") or 0) > now]
    soon = [(k, v) for k, v in act if float(v["until"]) - now < 2 * 86400]
    lines = [f"<b>Subscribers</b> · {len(act)} active", ""]
    lines += [f"• {subs.who(v, k)} · until {subs.until_text(v['until'])}" for k, v in act[:20]] or ["<i>No active members.</i>"]
    if soon:
        lines += ["", "<b>Expiring within 48 h</b>"] + [f"• {subs.who(v, k)} · {subs.until_text(v['until'])}" for k, v in soon]
    return "\n".join(lines), KB([[B("Grant days", callback_data="a:ask:grant"), B("Revoke", callback_data="a:ask:revoke")],
                                 BACK])


def pay_view(state):
    now = time.time()
    lines = ["<b>Payments</b> · Telegram Stars", "",
             f"Revenue: <b>{stars.stars(stars.revenue(state, 7))}</b> 7 d · <b>{stars.stars(stars.revenue(state, 30))}</b> 30 d"]
    rec = stars.recent(state, 8)
    if rec:
        lines += ["", "<b>Recent Stars payments</b>"]
        for cid, v in rec:
            lines.append(f"• {subs.who(subs.rec(state, v['chat']), v['chat'])} · {stars.stars(v['amount'])} · "
                         f"{esc(stars.plans(state)[v['plan']]['name'])} · {subs.until_text(float(v['at']))}"
                         + (" · <b>refunded</b>" if v.get("refunded_at") else "")
                         + f"\n  <code>{esc(cid)}</code>")
        lines.append("<i>/refund charge_id refunds and removes the days.</i>")
    else:
        lines += ["", "<i>No Stars payments yet.</i>"]
    lines += ["", "USDT checkout: " + ("<b>on</b>" if stars.usdt_on(state) else "off") + " · /usdt on|off"]
    if not stars.usdt_on(state) and not pay.p(state)["unm"] and not any(v.get("pending_tx") for v in subs.subs(state).values()):
        return "\n".join(lines), KB([BACK])
    text, kb = usdt_pay_view(state)
    return "\n".join(lines) + "\n\n" + text, kb


def usdt_pay_view(state):
    d = pay.p(state)
    addr = pay.address(state)
    lines = ["<b>USDT BEP20</b>", "",
             "Address: " + (f"<code>{addr}</code>" if addr else "<i>not set</i>"),
             "Auto-check: " + ("on" if pay.Rpc().enabled else "<i>off (NODEREAL_API_KEY not set): pasted hashes go to you</i>")]
    if d.get("poll_at"):
        lines.append(f"Last chain check: {subs.until_text(float(d['poll_at']))}")
    rows = []
    open_inv = [(k, v) for k, v in d["inv"].items() if float(v["exp"]) > time.time()]
    if open_inv:
        lines += ["", "<b>Open invoices</b>"] + [f"• {subs.who(subs.rec(state, k), k)} · {v['amount']} USDT · "
                                                 f"{pay.plans(state)[v['plan']]['name']}" for k, v in open_inv[:10]]
    pend = [(k, v) for k, v in subs.subs(state).items() if v.get("pending_tx")]
    if pend:
        lines += ["", "<b>Pasted hashes to check</b>"]
        for k, v in pend[:6]:
            tx = v["pending_tx"]["tx"]
            lines.append(f"• {subs.who(v, k)} · <a href=\"{pay.scan_url(tx)}\">{tx[:12]}…</a>")
            rows.append([B(f"Approve {pay.plans(state)[pk]['name']}", callback_data=f"s:ok:{k}:{pk}") for pk in pay.PLAN_ORDER]
                        + [B("Reject", callback_data=f"s:no:{k}")])
    if d["unm"]:
        lines += ["", "<b>Unmatched payments</b>"]
        for sid, u in list(d["unm"].items())[:6]:
            lines.append(f"• {u['amount']} USDT from <code>{u['from'][:10]}…</code> · "
                         f"<a href=\"{pay.scan_url(u['tx'])}\">tx</a> · /assign {sid} user_id")
            rows.append([B(f"Ignore {u['amount']}", callback_data=f"s:ign:{sid}")])
    recent = sorted(((t, v) for t, v in d["used"].items() if v.get("via") != "ignored"),
                    key=lambda kv: -float(kv[1].get("at") or 0))[:5]
    if recent:
        lines += ["", "<b>Recent verified</b>"] + [
            f"• {subs.who(subs.rec(state, v['chat']), v['chat'])} · {pay.usdt(float(v.get('usdt') or 0))} USDT · "
            f"{v.get('via')} · {subs.until_text(float(v['at']))}" for t, v in recent]
    rows.append([B("Set address", callback_data="a:ask:addr")])
    rows.append(BACK)
    return "\n".join(lines), KB(rows)


def price_view(state):
    ly = pay.loyalty(state)
    lines = ["<b>Pricing</b> · Telegram Stars", ""] + [f"• {stars.plan_label(state, k)}" for k in stars.PLAN_ORDER]
    lines += ["", f"Loyalty: " + (f"{stars.stars(stars.loyalty_off(state))} off after {ly['after']} paid periods in a row"
                                  if ly["on"] else "off")]
    if stars.usdt_on(state):
        lines += ["", "<i>USDT checkout is on: /price usdt 2weeks 6.99 · /promo usdt monthly 12.99</i>"]
    return "\n".join(lines), KB([
        [B("2 Weeks price", callback_data="a:ask:p2weeks"), B("Monthly price", callback_data="a:ask:pmonthly")],
        [B("Monthly promo", callback_data="a:ask:romonthly"), B("Promo off", callback_data="a:promo_off")],
        [B("Loyalty amount", callback_data="a:ask:loyalty"),
         B("Loyalty " + ("off" if ly["on"] else "on"), callback_data="a:loy_toggle")],
        BACK])


def refs_view(state):
    r = refs.refs(state)
    lines = ["<b>Referrals & withdrawals</b>", ""]
    rows = []
    if r["wd"]:
        for k, req in list(r["wd"].items())[:8]:
            lines.append(f"• {subs.who(subs.rec(state, k), k)} · {fmt.naira(req['ngn'])} · {esc(refs.details_text(req))}"
                         + (" · approved" if req.get("approved_at") else ""))
            rows.append(([] if req.get("approved_at") else [B("Approve", callback_data=f"s:wa:{k}")])
                        + [B(f"Mark paid {fmt.naira(req['ngn'])}", callback_data=f"s:wp:{k}"),
                           B("Reject", callback_data=f"s:wr:{k}")])
    else:
        lines.append("<i>No withdrawal requests waiting.</i>")
    owed = refs.owed(state)
    lines += ["", f"Balances owed: <b>{fmt.naira(sum(b for _, _, b in owed))}</b> across {len(owed)} user(s)"]
    rows.append(BACK)
    return "\n".join(lines), KB(rows)


def settings_view(state, scanner):
    off = set(state.data.get("books_off") or [])
    lines = ["<b>Settings</b>", "",
             f"Bank: <b>{fmt.naira(float(state['bank']))}</b> · Min margin: <b>{float(state['min']):g}%</b>",
             f"New-deal alerts: <b>{'on' if adminops.alerts_on(state) else 'off'}</b>", "",
             "Books (tap to switch on/off):"]
    btns = [B(("· " if b.name in off else "✓ ") + b.name, callback_data=f"a:book:{b.name}") for b in scanner.books]
    rows = [[B("Set bank", callback_data="a:ask:bank"), B("Set min margin", callback_data="a:ask:min")],
            [B("Alerts " + ("off" if adminops.alerts_on(state) else "on"), callback_data="a:alerts")]]
    rows += [btns[i:i + 3] for i in range(0, len(btns), 3)]
    rows.append(BACK)
    return "\n".join(lines), KB(rows)


def stats_view(state):
    now = time.time()
    act = sum(1 for v in subs.subs(state).values() if float(v.get("until") or 0) > now)
    p7, p30 = plays.published_since(state, now - 7 * 86400), plays.published_since(state, now - 30 * 86400)
    res = [plays.result_pct(state, p.get("title"), p.get("start")) for p in p30]
    settled = [x for x in res if x is not None]
    lines = ["<b>Stats</b>", "",
             f"Members active: <b>{act}</b> · ever subscribed: <b>{sum(1 for v in subs.subs(state).values() if v.get('approvals'))}</b>",
             f"Revenue: <b>{stars.stars(stars.revenue(state, 7))}</b> this week · "
             f"<b>{stars.stars(stars.revenue(state, 30))}</b> this month"
             + (f" · USDT {pay.usdt(subs.revenue(state, 30))} this month" if stars.usdt_on(state) else ""),
             f"Plays published: <b>{len(p7)}</b> in 7 d · <b>{len(p30)}</b> in 30 d",
             f"Results (30 d): <b>{len(settled)}</b> settled"
             + (f", average <b>{sum(settled) / len(settled):+.2f}%</b> per play" if settled else "")]
    return "\n".join(lines), KB([BACK])


def diag_view(state, scanner):
    ls = scanner.last_scan or {}
    lines = ["<b>Diagnostics</b>", ""]
    for b in scanner.books:
        dot = "🟢" if b.ok else ("⚪" if b.ok is None else "🔴")
        lines.append(f"{dot} {esc(b.name)} · {esc(str(b.status))[:80]}")
    now = time.time()
    if scanner.relay.data:
        lines += ["", "Relay: " + ", ".join(f"{esc(k)} {int((now - v['at']) // 60)} min" for k, v in scanner.relay.data.items())]
    lines += ["", f"Last scan: {esc(str(ls.get('at') or 'never'))} · {ls.get('events', 0)} events · {ls.get('deals', 0)} deals",
              f"Payments: Telegram Stars · USDT checkout {'on' if stars.usdt_on(state) else 'off'}"
              + ((f" · chain auto-check {'on' if pay.Rpc().enabled else 'off'}"
                  + (f" · last error {esc(str(pay.p(state).get('poll_err'))[:60])}" if pay.p(state).get("poll_err") else ""))
                 if stars.usdt_on(state) else ""),
              f"Stake boosts: {esc(scanner.stake_boosts()) if hasattr(scanner, 'stake_boosts') else 'n/a'}"]
    return "\n".join(lines), KB([BACK])


PROMPTS = {"grant": "Send: <code>user_id days</code> (e.g. <code>12345 14</code>)",
           "revoke": "Send the <code>user_id</code> to revoke.",
           "addr": "Send your USDT BEP20 address (0x… 40 hex characters).",
           "p2weeks": "Send the 2 Weeks price in Stars (e.g. <code>540</code>).",
           "pmonthly": "Send the Monthly list price in Stars (e.g. <code>2160</code>).",
           "romonthly": "Send the Monthly launch price in Stars (e.g. <code>1000</code>).",
           "loyalty": "Send the loyalty discount in Stars (e.g. <code>75</code>).",
           "bank": "Send your bank in naira (e.g. <code>70000</code>).",
           "min": "Send the minimum margin in % (e.g. <code>1</code>)."}


async def apply_value(bot, state, kind: str, raw: str) -> str:
    """Apply a typed admin value. Returns a short result line (raises ValueError with a reason)."""
    raw = (raw or "").strip()
    if kind == "grant":
        a = raw.split()
        if len(a) != 2 or not a[0].lstrip("-").isdigit():
            raise ValueError("send user_id and days")
        until = await adminops.grant(bot, state, a[0], a[1], src="bot")
        return f"Access for {a[0]} until {subs.until_text(until)}."
    if kind == "revoke":
        adminops.revoke(state, raw, src="bot")
        return f"Revoked {raw}."
    if kind == "addr":
        a = pay.valid_address(raw)
        if not a:
            raise ValueError("that isn't a 0x address with 40 hex characters")
        state["pay_addr"] = a
        return f"Address saved: {a}"
    if kind in ("p2weeks", "pmonthly", "romonthly"):
        v = raw.lower().replace("stars", "").replace(",", "").strip()
        if kind.startswith("ro"):
            adminops.set_promo(state, kind[2:], v, src="bot")
        else:
            adminops.set_price(state, kind[1:], v, src="bot")
        return "Price saved."
    if kind == "loyalty":
        adminops.set_loyalty(state, raw.lower().replace("stars", "").strip(), src="bot")
        return "Loyalty saved."
    if kind == "bank":
        v = subs._amount(raw)
        if v is None:
            raise ValueError("not an amount")
        adminops.set_bank(state, v, src="bot")
        return f"Bank set to {fmt.naira(v)}."
    if kind == "min":
        v = adminops.set_min(state, raw, src="bot")
        return f"Min margin {v:g}%."
    raise ValueError("unknown setting")


VIEWS = {"subs": lambda st, sc: subs_view(st), "pay": lambda st, sc: pay_view(st),
         "price": lambda st, sc: price_view(st), "refs": lambda st, sc: refs_view(st),
         "set": settings_view, "stats": lambda st, sc: stats_view(st), "diag": diag_view, "rev": review_view,
         "home": home_view}


async def on_button(update, ctx, state, scanner, show, run_scan=None):
    """show(chat_id, message_id, text, markup) edits in place. run_scan(chat_id) runs a scan with progress."""
    q = update.callback_query
    chat_id = q.message.chat_id
    if not is_owner(state, chat_id):
        await q.answer("Not allowed.", show_alert=True)
        return False
    parts = (q.data or "").split(":")
    what = parts[1] if len(parts) > 1 else "home"
    mid = q.message.message_id
    bd = ctx.application.bot_data
    if what == "scan":
        if scanner.lock.locked():
            await q.answer("A scan is already running.")
            return True
        await q.answer("Scanning…")
        if run_scan:
            await run_scan(chat_id)
        return True
    if what == "ask":
        kind = parts[2] if len(parts) > 2 else ""
        bd["admin_await"] = (kind, chat_id, mid)
        await q.answer()
        await show(chat_id, mid, f"<b>{esc(kind)}</b>\n\n{PROMPTS.get(kind, 'Send the value.')}",
                   KB([[B("Cancel", callback_data="a:home")]]))
        return True
    if what == "promo_off":
        adminops.promo_off(state, src="bot")
        await state.save()
        what = "price"
    elif what == "loy_toggle":
        adminops.set_loyalty_on(state, not pay.loyalty(state)["on"], src="bot")
        await state.save()
        what = "price"
    elif what == "alerts":
        adminops.set_alerts(state, not adminops.alerts_on(state), src="bot")
        await state.save()
        what = "set"
    elif what == "book":
        adminops.toggle_book(state, parts[2] if len(parts) > 2 else "", src="bot")
        await state.save()
        what = "set"
    bd.pop("admin_await", None)
    await q.answer()
    text, markup = VIEWS.get(what, home_view)(state, scanner)
    await show(chat_id, mid, text, markup)
    return True


async def on_text(update, ctx, state, scanner, show) -> bool:
    bd = ctx.application.bot_data
    w = bd.get("admin_await")
    chat_id = update.effective_chat.id
    if not w or not is_owner(state, chat_id) or w[1] != chat_id:
        return False
    kind, _, mid = w
    try:
        msg = await apply_value(ctx.bot, state, kind, update.effective_message.text or "")
    except (ValueError, TypeError) as e:
        await show(chat_id, mid, f"<b>{esc(kind)}</b>\n\n{esc(str(e))}. {PROMPTS.get(kind, '')}",
                   KB([[B("Cancel", callback_data="a:home")]]))
        return True
    bd.pop("admin_await", None)
    await state.save()
    back = {"grant": "subs", "revoke": "subs", "addr": "pay", "bank": "set", "min": "set"}.get(kind, "price")
    text, markup = VIEWS[back](state, scanner)
    await show(chat_id, mid, f"✅ {esc(msg)}\n\n" + text, markup)
    return True
