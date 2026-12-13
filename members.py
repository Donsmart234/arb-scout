"""Member retention: lapse nudges and the personal profit tracker (/stats, Mini App).

Nudges: when a membership lapses, again 3 days later and at most once more at 7 days, a lapsed member is told how
many plays were published meanwhile and, only from SETTLED results, about what they returned on a ₦10,000 bankroll
per play. Never invented: no settled results means the count only. A member can stop these reminders.

Tracker: members tap "I placed this" on a play (optionally typing the amount they actually staked). Their stats
(staked, profit, ROI, plays, winning streak) use the settled result of each play (plays.result_pct)."""
from __future__ import annotations

import time
from html import escape as esc

from telegram import InlineKeyboardButton as B, InlineKeyboardMarkup as KB

import fmt
import plays
import subs

NUDGE_AT = (0, 3 * 86400, 7 * 86400)
NUDGE_WINDOW = 2 * 86400          # a stage missed by more than this (e.g. bot was down) is skipped, not sent late
NUDGE_BANK = 10_000.0
MAX_PLACED = 300


# ---------- nudges ----------

def away_summary(state, since: float, now: float | None = None) -> tuple[int, float | None, int]:
    """(plays published since, total profit on ₦10,000 per play from settled ones or None, settled count)."""
    ps = plays.published_since(state, since, now)
    pcts = [x for x in (plays.result_pct(state, p.get("title"), p.get("start")) for p in ps) if x is not None]
    return len(ps), (round(sum(pcts) / 100 * NUDGE_BANK) if pcts else None), len(pcts)


def nudge_text(n: int, profit: float | None, settled: int) -> str:
    line = f"<b>While you were away:</b> {n} play{'s' if n != 1 else ''} published"
    if profit is not None:
        line += (f", about <b>{fmt.signed_naira(profit)}</b> on a {fmt.naira(NUDGE_BANK)} bankroll per play "
                 f"(from {settled} settled result{'s' if settled != 1 else ''})")
    return (line + ".\n\n<i>Past results don't guarantee future ones. Like any market, edges carry risk. Only stake "
                   "what you can afford.</i>")


def nudge_kb(state) -> KB:
    return KB([[B(f"Renew · {subs.price(state)}", callback_data="s:sub")],
               [B("Stop these reminders", callback_data="s:nstop")]])


async def nudge_tick(bot, state, now: float | None = None) -> int:
    now = now or time.time()
    changed = 0
    for sid, s in list(subs.subs(state).items()):
        if state.owner is not None and str(sid) == str(state.owner):
            continue
        until = float(s.get("until") or 0)
        if until <= 0 or until > now or s.get("nudge_off"):
            continue
        done = s.setdefault("nudged", {}).setdefault(str(int(until)), [])
        due = [i for i, at in enumerate(NUDGE_AT) if i not in done and until + at <= now]
        if not due:
            continue
        stage = due[-1]
        changed += 1
        done.extend(due)                      # older missed stages are never sent late
        if now - (until + NUDGE_AT[stage]) > NUDGE_WINDOW:
            continue
        n, profit, settled = away_summary(state, until, now)
        if n == 0:
            continue
        await subs._send(bot, sid, nudge_text(n, profit, settled), nudge_kb(state))
    return changed


# ---------- tracker ----------

def placed(state, chat_id) -> list:
    return subs.rec(state, chat_id).setdefault("placed", [])


def mark_placed(state, chat_id, deal, stake: float | None = None, now: float | None = None) -> dict:
    lst = placed(state, chat_id)
    key = deal.key
    for e in lst:
        if e["key"] == key:
            if stake:
                e["stake"] = float(stake)
            return e
    e = {"key": key, "title": deal.title, "start": deal.start_utc.isoformat() if getattr(deal, "start_utc", None) else None,
         "stake": float(stake or subs.rec(state, chat_id).get("bank") or subs.DEFAULT_BANK), "at": int(now or time.time())}
    lst.insert(0, e)
    del lst[MAX_PLACED:]
    return e


def stats(state, chat_id) -> dict:
    rows = []
    for e in placed(state, chat_id):
        pct = plays.result_pct(state, e.get("title"), e.get("start"))
        rows.append((e, pct))
    settled = [(e, p) for e, p in rows if p is not None]
    staked = sum(float(e["stake"]) for e, _ in rows)
    s_staked = sum(float(e["stake"]) for e, _ in settled)
    profit = sum(float(e["stake"]) * p / 100 for e, p in settled)
    streak = 0
    for e, p in sorted(settled, key=lambda x: -float(x[0].get("at") or 0)):
        if p > 0:
            streak += 1
        else:
            break
    return {"plays": len(rows), "settled": len(settled), "open": len(rows) - len(settled), "staked": round(staked),
            "settled_staked": round(s_staked), "profit": round(profit),
            "roi": round(profit / s_staked * 100, 1) if s_staked else None, "streak": streak}


def stats_text(state, chat_id) -> str:
    st = stats(state, chat_id)
    if not st["plays"]:
        return ("<b>Your stats</b>\n\nNo plays marked yet. Open a play and tap <b>I placed this</b> to track your "
                "results here.")
    roi = f"{st['roi']:+.1f}%" if st["roi"] is not None else "—"
    return (f"<b>Your stats</b>\n\n"
            f"Plays placed: <b>{st['plays']}</b> ({st['settled']} settled, {st['open']} open)\n"
            f"Total staked: <b>{fmt.naira(st['staked'])}</b>\n"
            f"Profit (settled): <b>{fmt.signed_naira(st['profit'])}</b>\n"
            f"ROI (settled): <b>{roi}</b>\n"
            f"Winning streak: <b>{st['streak']}</b>\n\n"
            "<i>Based on settled results and the stakes you entered. " + subs.RISK_PLAIN.format(brand="Arbix").split(": ", 1)[-1] + "</i>")


async def on_text(update, ctx, state, scanner) -> bool:
    """Typed actual stake after 'I placed this'."""
    chat_id = update.effective_chat.id
    waiting = ctx.application.bot_data.setdefault("await_stake", {})
    key = waiting.get(chat_id)
    if not key:
        return False
    v = subs._amount(update.effective_message.text or "")
    if v is None:
        await update.effective_message.reply_text("That doesn't look like an amount. Try e.g. 20000, or tap Done.")
        return True
    waiting.pop(chat_id, None)
    for e in placed(state, chat_id):
        if e["key"] == key:
            e["stake"] = v
    await state.save()
    await ctx.bot.send_message(chat_id, f"Saved: you staked <b>{fmt.naira(v)}</b>.\n\n" + stats_text(state, chat_id),
                               reply_markup=KB([[B("Plays", callback_data="s:deals")]]), **subs.HTML)
    return True


async def placed_button(q, ctx, state, scanner, chat_id, what, arg):
    if what == "pls":                 # Done: skip typing a stake
        ctx.application.bot_data.setdefault("await_stake", {}).pop(chat_id, None)
        await q.answer()
        return await subs._show(ctx.bot, chat_id, q.message.message_id, stats_text(state, chat_id),
                                KB([[B("Plays", callback_data="s:deals")]]))
    deal = next((d for d in subs.visible(state, scanner) if str(d.num) == arg), None)
    if deal is None:
        deal = next((d for d in scanner.deals if str(d.num) == arg
                     and (plays.book(state).get(d.key) or {}).get("status") == "published"), None)
    if deal is None:
        await q.answer("That play has expired.", show_alert=True)
        return
    e = mark_placed(state, chat_id, deal)
    await state.save()
    ctx.application.bot_data.setdefault("await_stake", {})[chat_id] = e["key"]
    await q.answer("Marked as placed")
    await ctx.bot.send_message(chat_id, f"<b>Marked as placed:</b> {esc(deal.title)}\nStake recorded: "
                                        f"<b>{fmt.naira(e['stake'])}</b> (your bank).\n\nType the amount you actually "
                                        "staked to correct it, or tap Done.",
                               reply_markup=KB([[B("Done", callback_data="s:pls")]]), **subs.HTML)
