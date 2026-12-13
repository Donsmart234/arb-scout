"""Paid subscribers: they only see sports deals (% return + stake split for their own bank) and bet on their own
accounts. No admin, sources, crypto, recap or scans. Access is granted by the owner after a manual transfer.
The bot never holds or moves anyone's money."""
from __future__ import annotations

import logging
import os
import time
from datetime import datetime, timezone
from html import escape as esc

from telegram import InlineKeyboardButton as B, InlineKeyboardMarkup as KB
from telegram.constants import ParseMode

import fmt

log = logging.getLogger("subs")
PRICE_NGN = float(os.environ.get("SUB_PRICE_NGN", "10000") or 10000)
PERIOD_DAYS = int(os.environ.get("SUB_DAYS", "7") or 7)
DEFAULT_BANK = 10_000.0
HTML = dict(parse_mode=ParseMode.HTML, disable_web_page_preview=True)
RISK = ("<i>Not risk-free: odds can move before you place every leg, and a bookie can void a bet or limit "
        "your account. Bet only what you can afford. You place every bet yourself.</i>")


def subs(state) -> dict:
    d = state.data.setdefault("subs", {})
    return d


def rec(state, chat_id, user=None) -> dict:
    s = subs(state).setdefault(str(chat_id), {"until": 0, "pending": 0, "bank": DEFAULT_BANK, "name": "", "user": ""})
    if user is not None:
        s["name"] = (user.full_name or "")[:60]
        s["user"] = (user.username or "")[:40]
    return s


def active(state, chat_id, now: float | None = None) -> bool:
    s = subs(state).get(str(chat_id))
    return bool(s and s.get("until", 0) > (now or time.time()))


def until_text(ts: float) -> str:
    return fmt.wat(datetime.fromtimestamp(ts, timezone.utc))


def visible(state, scanner) -> list:
    m = float(state["min"])
    return [d for d in scanner.deals if d.kind in ("sport", "boost") and d.margin >= m]


def price() -> str:
    return fmt.naira(PRICE_NGN) + (" a week" if PERIOD_DAYS == 7 else f" for {PERIOD_DAYS} days")


def who(s: dict, chat_id) -> str:
    u = f"@{s['user']}" if s.get("user") else ""
    return " ".join(x for x in (esc(s.get("name") or ""), esc(u), f"<code>{chat_id}</code>") if x)


# ---------- views ----------

def home_view(state, scanner, chat_id):
    s = rec(state, chat_id)
    if active(state, chat_id):
        n = len(visible(state, scanner))
        text = ("<b>Arb Scout</b>\n<i>Sure-bet deals from Nigerian bookies: bet every outcome on different sites "
                "so the profit is locked whoever wins.</i>\n\n"
                f"Access until <b>{until_text(s['until'])}</b>\n"
                f"Your bank <code>{fmt.naira(float(s.get('bank') or DEFAULT_BANK))}</code>\n"
                f"Open deals now: <b>{n}</b>\n\n" + RISK)
        return text, KB([[B("Deals", callback_data="s:deals"), B("Set my bank", callback_data="s:bank")]])
    pend = s.get("pending") and time.time() - s["pending"] < 3 * 86400
    live = visible(state, scanner)
    teaser = (f"<b>{len(live)} deal{'s' if len(live) != 1 else ''} live now · best {max(d.margin for d in live):+.1f}%</b>\n"
              "<i>Locked. Subscribe to see the match, bookies and exact stakes.</i>\n" if live else
              "<i>No deals live this minute. New ones are sent to subscribers the moment they appear.</i>\n")
    text = ("<b>Arb Scout</b>\n<i>Sure-bet deals from Nigerian bookies: bet every outcome on different sites "
            "so the profit is locked whoever wins. Each deal shows the % return and exactly how much to stake on "
            "each site for your bank.</i>\n\n"
            + teaser + "\n"
            f"Access: <b>{price()}</b>\n"
            + ("\n<b>Payment sent, waiting for approval.</b> You'll get a message here once it's approved.\n" if pend else "")
            + "\n" + RISK)
    return text, KB([[B(f"Subscribe · {price()}", callback_data="s:sub")]])


def list_view(state, scanner, chat_id):
    deals = fmt.by_start(visible(state, scanner))[:10]
    if not deals:
        return ("<b>No open deals right now.</b>\n<i>New ones are sent to you here the moment they appear.</i>",
                KB([[B("Back", callback_data="s:home")]]))
    rate, _ = scanner.fx
    bank = float(rec(state, chat_id).get("bank") or DEFAULT_BANK)
    text = fmt.deals_list(deals, bank, rate)
    btns = [B(fmt.KEYCAPS[i] if i < len(fmt.KEYCAPS) else str(i + 1), callback_data=f"s:det:{d.num}")
            for i, d in enumerate(deals)]
    return text, KB([btns[i:i + 5] for i in range(0, len(btns), 5)] + [[B("Back", callback_data="s:home")]])


def deal_view(state, scanner, chat_id, deal):
    rate, live = scanner.fx
    bank = float(rec(state, chat_id).get("bank") or DEFAULT_BANK)
    return fmt.sport_text(deal, bank, rate, live), KB([[B("Back to deals", callback_data="s:deals")]])


# ---------- handlers (called by bot.py for any chat that isn't the owner) ----------

async def _show(bot, chat_id, message_id, text, markup):
    if message_id:
        try:
            await bot.edit_message_text(text, chat_id=chat_id, message_id=message_id, reply_markup=markup, **HTML)
            return
        except Exception as e:  # noqa: BLE001
            if "not modified" in str(e).lower():
                return
    await bot.send_message(chat_id, text, reply_markup=markup, **HTML)


async def on_start(update, ctx, state, scanner):
    chat = update.effective_chat
    if chat.type != "private":
        return
    rec(state, chat.id, update.effective_user)
    await state.save()
    text, markup = home_view(state, scanner, chat.id)
    await update.effective_message.reply_text(text, reply_markup=markup, **HTML)


async def on_deals(update, ctx, state, scanner):
    chat_id = update.effective_chat.id
    if not active(state, chat_id):
        return await on_start(update, ctx, state, scanner)
    text, markup = list_view(state, scanner, chat_id)
    await update.effective_message.reply_text(text, reply_markup=markup, **HTML)


async def on_bank(update, ctx, state, scanner, args):
    chat_id = update.effective_chat.id
    if not active(state, chat_id):
        return await on_start(update, ctx, state, scanner)
    v = _amount(" ".join(args or []))
    if v is None:
        ctx.application.bot_data.setdefault("await_sub_bank", set()).add(chat_id)
        await update.effective_message.reply_text(
            "Type your bank in naira, e.g. <code>20000</code>. Every deal is then split for that amount.", **HTML)
        return
    await _set_bank(ctx, state, scanner, chat_id, v)


async def on_text(update, ctx, state, scanner) -> bool:
    chat_id = update.effective_chat.id
    waiting = ctx.application.bot_data.get("await_sub_bank", set())
    if chat_id not in waiting:
        return False
    v = _amount(update.effective_message.text or "")
    if v is None:
        await update.effective_message.reply_text("That doesn't look like an amount. Try e.g. 20000.")
        return True
    waiting.discard(chat_id)
    await _set_bank(ctx, state, scanner, chat_id, v)
    return True


def _amount(raw: str):
    raw = raw.lower().replace("₦", "").replace(",", "").replace("naira", "").strip()
    mult = 1000 if raw.endswith("k") else 1
    try:
        v = float(raw.rstrip("k").strip()) * mult
    except ValueError:
        return None
    return v if 100 <= v <= 100_000_000 else None


async def _set_bank(ctx, state, scanner, chat_id, v):
    rec(state, chat_id)["bank"] = v
    await state.save()
    text, markup = home_view(state, scanner, chat_id)
    await ctx.bot.send_message(chat_id, f"Bank set to <b>{fmt.naira(v)}</b>.\n\n" + text, reply_markup=markup, **HTML)


async def on_button(update, ctx, state, scanner):
    q = update.callback_query
    chat_id = q.message.chat_id
    parts = (q.data or "").split(":")
    what = parts[1] if len(parts) > 1 else ""
    if what in ("ok", "no", "ext"):          # owner-only approvals
        if chat_id != state.owner:
            await q.answer()
            return
        return await _decide(q, ctx, state, what, parts[2] if len(parts) > 2 else "")
    s = rec(state, chat_id, update.effective_user)
    if what == "home":
        await q.answer()
        ctx.application.bot_data.get("await_sub_bank", set()).discard(chat_id)
        return await _show(ctx.bot, chat_id, q.message.message_id, *home_view(state, scanner, chat_id))
    if what == "sub":
        await q.answer()
        pay = (state.data.get("payinfo") or "").strip()
        text = (f"<b>Subscribe · {price()}</b>\n\n"
                + (f"Pay to:\n{esc(pay)}\n\n" if pay else "Payment details are being set up. Please check back soon.\n\n")
                + "Use your Telegram name as the transfer narration, then tap <b>I've paid</b>. "
                  "Access starts once the payment is confirmed.\n\n" + RISK)
        rows = ([[B("I've paid", callback_data="s:paid")]] if pay else []) + [[B("Back", callback_data="s:home")]]
        return await _show(ctx.bot, chat_id, q.message.message_id, text, KB(rows))
    if what == "paid":
        if s.get("pending") and time.time() - s["pending"] < 600:
            await q.answer("Already sent. Waiting for approval.", show_alert=True)
            return
        s["pending"] = time.time()
        await state.save()
        await q.answer()
        if state.owner is not None:
            try:
                await ctx.bot.send_message(
                    state.owner, f"<b>New payment to confirm</b>\n{who(s, chat_id)} says they paid {price()}.\n"
                                 "Check your account, then approve or reject.",
                    reply_markup=KB([[B(f"Approve {PERIOD_DAYS} days", callback_data=f"s:ok:{chat_id}"),
                                      B("Reject", callback_data=f"s:no:{chat_id}")]]), **HTML)
            except Exception as e:  # noqa: BLE001
                log.warning("owner notify failed: %s", type(e).__name__)
        return await _show(ctx.bot, chat_id, q.message.message_id, *home_view(state, scanner, chat_id))
    if not active(state, chat_id):
        await q.answer("Your access has ended. Subscribe to see deals.", show_alert=True)
        return await _show(ctx.bot, chat_id, q.message.message_id, *home_view(state, scanner, chat_id))
    if what == "deals":
        await q.answer()
        return await _show(ctx.bot, chat_id, q.message.message_id, *list_view(state, scanner, chat_id))
    if what == "bank":
        await q.answer()
        ctx.application.bot_data.setdefault("await_sub_bank", set()).add(chat_id)
        return await _show(ctx.bot, chat_id, q.message.message_id,
                           f"Your bank is <code>{fmt.naira(float(s.get('bank') or DEFAULT_BANK))}</code>.\n"
                           "Type the new amount in naira, e.g. <code>20000</code>.",
                           KB([[B("Cancel", callback_data="s:home")]]))
    if what == "det":
        n = parts[2] if len(parts) > 2 else ""
        deal = next((d for d in visible(state, scanner) if str(d.num) == n), None)
        if not deal:
            await q.answer("That deal has closed. Here are the current ones.", show_alert=True)
            return await _show(ctx.bot, chat_id, q.message.message_id, *list_view(state, scanner, chat_id))
        await q.answer()
        return await _show(ctx.bot, chat_id, q.message.message_id, *deal_view(state, scanner, chat_id, deal))
    await q.answer()


async def grant(state, chat_id, days: float, now: float | None = None) -> float:
    now = now or time.time()
    s = rec(state, chat_id)
    s["until"] = max(now, float(s.get("until") or 0)) + days * 86400
    s["pending"] = 0
    await state.save()
    return s["until"]


async def _decide(q, ctx, state, what, sid):
    if not sid.lstrip("-").isdigit():
        await q.answer()
        return
    s = subs(state).get(sid)
    if s is None:
        await q.answer("Unknown user.", show_alert=True)
        return
    if what in ("ok", "ext"):
        until = await grant(state, int(sid), PERIOD_DAYS)
        await q.answer("Approved")
        await q.edit_message_text(f"Approved: {who(s, sid)} until {until_text(until)}.", **HTML)
        try:
            await ctx.bot.send_message(int(sid), f"<b>Payment confirmed.</b> You have access until "
                                                 f"<b>{until_text(until)}</b>. New deals arrive here automatically.",
                                       reply_markup=KB([[B("Deals", callback_data="s:deals"),
                                                         B("Set my bank", callback_data="s:bank")]]), **HTML)
        except Exception as e:  # noqa: BLE001
            log.warning("sub notify failed: %s", type(e).__name__)
    else:
        s["pending"] = 0
        await state.save()
        await q.answer("Rejected")
        await q.edit_message_text(f"Rejected: {who(s, sid)}.", **HTML)
        try:
            await ctx.bot.send_message(int(sid), "We couldn't confirm your payment. If you did pay, send the "
                                                 "receipt to the admin and tap I've paid again.",
                                       reply_markup=KB([[B("Subscribe", callback_data="s:sub")]]), **HTML)
        except Exception as e:  # noqa: BLE001
            log.warning("sub notify failed: %s", type(e).__name__)


# ---------- owner commands ----------

def subs_text(state) -> str:
    now = time.time()
    rows = sorted(subs(state).items(), key=lambda kv: -float(kv[1].get("until") or 0))
    act = [(k, v) for k, v in rows if v.get("until", 0) > now]
    pend = [(k, v) for k, v in rows if v.get("pending") and v.get("until", 0) <= now]
    lines = [f"<b>Subscribers</b> · {len(act)} active · {price()}",
             f"Income this period (est.): <b>{fmt.naira(len(act) * PRICE_NGN)}</b>", ""]
    lines += [f"• {who(v, k)} · until {until_text(v['until'])}" for k, v in act] or ["<i>No active subscribers.</i>"]
    if pend:
        lines += ["", "<b>Waiting for approval</b>"] + [f"• {who(v, k)}" for k, v in pend]
    pay = (state.data.get("payinfo") or "").strip()
    lines += ["", "Payment details: " + (esc(pay) if pay else "<i>not set. Use /payinfo</i>"),
              "", "<i>/grant id [days] · /revoke id · /payinfo bank, account no, name</i>"]
    return "\n".join(lines)


async def notify(bot, state, scanner, fresh) -> int:
    """Send newly found sports deals to every active subscriber, split for their own bank."""
    deals = [d for d in fresh if d.kind in ("sport", "boost") and d.margin >= float(state["min"])]
    if not deals:
        return 0
    rate, _ = scanner.fx
    sent = 0
    now = time.time()
    best = max(d.margin for d in deals)
    for sid, s in list(subs(state).items()):
        if not active(state, sid):
            if now - float(s.get("teased") or 0) < 86400:     # at most one locked teaser a day
                continue
            s["teased"] = now
            n = len(deals)
            try:
                await bot.send_message(int(sid), f"<b>{n} new deal{'s' if n != 1 else ''} just went live · best "
                                                 f"{best:+.1f}%</b>\n<i>Locked. Subscribe to see the match, bookies "
                                                 "and exact stakes.</i>",
                                       reply_markup=KB([[B(f"Subscribe · {price()}", callback_data="s:sub")]]), **HTML)
            except Exception as e:  # noqa: BLE001
                log.warning("teaser failed: %s", type(e).__name__)
            continue
        n = len(deals)
        text = fmt.deals_list(fmt.by_start(deals)[:10], float(s.get("bank") or DEFAULT_BANK), rate,
                              f"{n} new deal{'s' if n != 1 else ''}")
        btns = [B(fmt.KEYCAPS[i] if i < len(fmt.KEYCAPS) else str(i + 1), callback_data=f"s:det:{d.num}")
                for i, d in enumerate(fmt.by_start(deals)[:10])]
        try:
            await bot.send_message(int(sid), text, reply_markup=KB([btns[i:i + 5] for i in range(0, len(btns), 5)]),
                                   **HTML)
            sent += 1
        except Exception as e:  # noqa: BLE001
            log.warning("sub alert failed: %s", type(e).__name__)
    return sent
