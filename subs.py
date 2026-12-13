"""Paid subscribers: they only see sports deals (% return + stake split for their own bank) and bet on their own
accounts. No admin, sources, recap or scans. Access is granted by the owner after a manual transfer.
The bot never holds or moves anyone's money."""
from __future__ import annotations

import logging
import os
import time
from datetime import datetime, timezone
from html import escape as esc

from telegram import InlineKeyboardButton as B, InlineKeyboardMarkup as KB, WebAppInfo
from telegram.constants import ParseMode

import config
import fmt
import plays
import preview
import refs

log = logging.getLogger("subs")
PRICE_NGN = float(os.environ.get("SUB_PRICE_NGN", "10000") or 10000)
PERIOD_DAYS = int(os.environ.get("SUB_DAYS", "7") or 7)
DEFAULT_BANK = 10_000.0
HTML = dict(parse_mode=ParseMode.HTML, disable_web_page_preview=True)
PITCH = ("{brand} spots rare opportunities in sports markets and sends you a clean, ready-to-use play: "
         "exactly what to do, sized for your bankroll.")
RISK_PLAIN = ("You stay in full control: {brand} never places bets or holds your money. Like any market, edges carry "
              "risk. Only stake what you can afford.")
RISK = "<i>" + RISK_PLAIN + "</i>"


def pitch() -> str:
    return esc(PITCH.format(brand=config.BRAND))


def risk() -> str:
    return RISK.format(brand=esc(config.BRAND))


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
    """Members only ever see plays the owner published, while their prices are fresh (20-min rule)."""
    return plays.live(state, scanner)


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
        text = (f"<b>{esc(config.BRAND)}</b>\n<i>{pitch()}</i>\n\n"
                f"Access until <b>{until_text(s['until'])}</b>\n"
                f"Your bank <code>{fmt.naira(float(s.get('bank') or DEFAULT_BANK))}</code>\n"
                f"Open plays now: <b>{n}</b>\n\n" + risk())
        return text, KB([[B("Plays", callback_data="s:deals"), B("Set my bank", callback_data="s:bank")],
                         [B("Refer & earn", callback_data="s:ref")]])
    pend = s.get("pending") and time.time() - s["pending"] < 3 * 86400
    text = (f"<b>{esc(config.BRAND)}</b>\n<i>{pitch()}</i>\n\n"
            "<b>How it works</b>\n" + preview.steps_text() + "\n\n"
            + preview.example_text(preview.example(state)) + "\n\n"
            + preview.locked_text(preview.locked(state, scanner)) + "\n\n"
            f"Membership: <b>{price()}</b>. Subscribe to unlock every play.\n"
            f"<i>{refs.pitch()}</i>\n"
            + ("\n<b>Payment sent, waiting for approval.</b> You'll get a message here once it's approved.\n" if pend else "")
            + "\n" + risk())
    rows = [[B(f"Subscribe · {price()}", callback_data="s:sub")]]
    if app_url():
        rows.append([B("How it works · open the app", web_app=WebAppInfo(url=app_url()))])
    rows.append([B("Refer & earn", callback_data="s:ref")])
    return text, KB(rows)


def app_url() -> str:
    return f"{config.PUBLIC_URL}/app" if config.PUBLIC_URL.startswith("https://") else ""


def bot_username(bot) -> str:
    try:
        return getattr(bot, "username", "") or ""
    except Exception:  # noqa: BLE001 - PTB raises before initialize()
        return ""


def ref_view(state, chat_id, username: str):
    a = refs.refs(state)["users"].get(str(chat_id)) or {}
    bal = refs.balance(state, chat_id)
    lk = refs.link(username, chat_id)
    req = refs.pending(state, chat_id)
    lines = ["<b>Refer & earn</b>", f"<i>{refs.pitch()}</i>", ""]
    lines += (["Your link:", f"<code>{esc(lk)}</code>", ""] if lk else
              [f"Your referral code: <code>ref_{chat_id}</code>", ""])
    lines += [f"Referrals: <b>{int(a.get('count') or 0)}</b>",
              f"Earned: <b>{fmt.naira(float(a.get('earned') or 0))}</b>",
              f"Paid out: <b>{fmt.naira(float(a.get('paid') or 0))}</b>",
              f"Balance: <b>{fmt.naira(bal)}</b> (≈ {fmt.usd(refs.to_usd(bal))})"]
    if req:
        lines += ["", f"<b>Withdrawal waiting:</b> {fmt.naira(req['ngn'])} · {esc(refs.details_text(req))}"]
    lines += ["", "<i>A referral counts when your friend's first payment is confirmed. "
                  f"Withdraw from {fmt.naira(refs.min_withdraw())}, to a Nigerian bank or as USDT. "
                  "Payouts are sent by hand by the admin.</i>"]
    rows = []
    if lk:
        rows.append([B("Share my link", url=refs.share_url(lk))])
    rows.append([B("Withdraw", callback_data="s:wd")])
    rows.append([B("Back", callback_data="s:home")])
    return "\n".join(lines), KB(rows)


def withdraw_start_view(state, chat_id):
    why = refs.can_withdraw(state, chat_id)
    if why:
        return esc(why), KB([[B("Back", callback_data="s:ref")]])
    bal = refs.balance(state, chat_id)
    text = (f"<b>Withdraw {fmt.naira(bal)}</b> (≈ {fmt.usd(refs.to_usd(bal))} at ₦{refs.usd_rate():,.0f}/$)\n\n"
            "How do you want to be paid?")
    return text, KB([[B("Naira · bank transfer", callback_data="s:wdm:ngn")],
                     [B("Dollars · USDT", callback_data="s:wdm:usd")],
                     [B("Cancel", callback_data="s:wdx")]])


def withdraw_confirm_view(state, chat_id, draft):
    bal = refs.balance(state, chat_id)
    req = dict(draft["details"], method=draft["method"])
    text = ("<b>Confirm withdrawal</b>\n\n"
            f"Amount: <b>{fmt.naira(bal)}</b> (≈ {fmt.usd(refs.to_usd(bal))} at ₦{refs.usd_rate():,.0f}/$)\n"
            f"Pay to: {esc(refs.details_text(req))}\n\n"
            "<i>Check the details carefully. The admin sends the money by hand; you'll get a message here when "
            "it's paid.</i>")
    return text, KB([[B("Confirm", callback_data="s:wdc"), B("Cancel", callback_data="s:wdx")]])


def expired_lines(state, scanner) -> str:
    old = plays.expired(state, scanner)[:5]
    if not old:
        return ""
    return "\n\n<b>Expired</b>\n" + "\n".join(f"⌛ <s>{esc(e.get('title') or '')}</s> · <i>Expired</i>" for e in old)


def list_view(state, scanner, chat_id):
    deals = fmt.by_start(visible(state, scanner))[:10]
    if not deals:
        return ("<b>No live plays right now.</b>\n<i>New ones are sent to you here the moment they're published.</i>"
                + expired_lines(state, scanner), KB([[B("Back", callback_data="s:home")]]))
    rate, _ = scanner.fx
    bank = float(rec(state, chat_id).get("bank") or DEFAULT_BANK)
    text = fmt.deals_list(deals, bank, rate, f"📊 {len(deals)} live play{'s' if len(deals) != 1 else ''}") + expired_lines(state, scanner)
    btns = [B(fmt.KEYCAPS[i] if i < len(fmt.KEYCAPS) else str(i + 1), callback_data=f"s:det:{d.num}")
            for i, d in enumerate(deals)]
    return text, KB([btns[i:i + 5] for i in range(0, len(btns), 5)] + [[B("Back", callback_data="s:home")]])


def deal_view(state, scanner, chat_id, deal):
    rate, live = scanner.fx
    bank = float(rec(state, chat_id).get("bank") or DEFAULT_BANK)
    return fmt.sport_text(deal, bank, rate, live), KB([[B("Back to plays", callback_data="s:deals")]])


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
    is_new = str(chat.id) not in subs(state)
    referrer = refs.parse_payload(getattr(ctx, "args", None))
    rec(state, chat.id, update.effective_user)
    refs.record_referral(state, chat.id, referrer, is_new)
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


def _drafts(ctx) -> dict:
    return ctx.application.bot_data.setdefault("wd_draft", {})


async def on_ref(update, ctx, state, scanner):
    chat = update.effective_chat
    if chat.type != "private":
        return
    if state.owner is not None and chat.id == state.owner:
        await update.effective_message.reply_text("Referral links are for your users. /subs shows the balances owed.")
        return
    rec(state, chat.id, update.effective_user)
    text, markup = ref_view(state, chat.id, bot_username(ctx.bot))
    await update.effective_message.reply_text(text, reply_markup=markup, **HTML)


async def on_withdraw(update, ctx, state, scanner):
    chat = update.effective_chat
    if chat.type != "private":
        return
    if state.owner is not None and chat.id == state.owner:
        await update.effective_message.reply_text("Withdrawals are for your users. /subs shows the balances owed.")
        return
    _drafts(ctx).pop(chat.id, None)
    text, markup = withdraw_start_view(state, chat.id)
    await update.effective_message.reply_text(text, reply_markup=markup, **HTML)


async def _withdraw_text(update, ctx, state, draft) -> None:
    chat_id = update.effective_chat.id
    raw = (update.effective_message.text or "").strip()
    if draft["method"] == "ngn":
        d = refs.valid_bank(raw)
        if not d:
            await update.effective_message.reply_text(
                "Send bank name, 10-digit account number and account name, separated by commas, e.g. "
                "<code>Opay, 0123456789, Ada Obi</code>.", **HTML)
            return
    else:
        a = refs.valid_address(draft["network"], raw)
        if not a:
            await update.effective_message.reply_text(
                f"That isn't a valid USDT {draft['network']} address. Paste it again"
                + (" (starts with T, 34 characters)." if draft["network"] == "TRC20" else " (starts with 0x, 42 characters)."))
            return
        d = {"network": draft["network"], "address": a}
    draft.update(details=d, step="confirm")
    text, markup = withdraw_confirm_view(state, chat_id, draft)
    await ctx.bot.send_message(chat_id, text, reply_markup=markup, **HTML)


async def on_text(update, ctx, state, scanner) -> bool:
    chat_id = update.effective_chat.id
    draft = _drafts(ctx).get(chat_id)
    if draft and draft.get("step") == "input":
        await _withdraw_text(update, ctx, state, draft)
        return True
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
    if what in ("ok", "no", "ext", "wp", "wr"):          # owner-only approvals
        if chat_id != state.owner:
            await q.answer()
            return
        if what in ("wp", "wr"):
            return await _decide_withdraw(q, ctx, state, what, parts[2] if len(parts) > 2 else "")
        return await _decide(q, ctx, state, what, parts[2] if len(parts) > 2 else "")
    s = rec(state, chat_id, update.effective_user)
    if what in ("ref", "wd", "wdm", "wdn", "wdc", "wdx"):
        return await _ref_button(q, ctx, state, chat_id, what, parts[2] if len(parts) > 2 else "")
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
                  "Access starts once the payment is confirmed.\n\n" + risk())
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
            await q.answer("That play has expired. Here are the live ones.", show_alert=True)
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
        first = int(s.get("approvals") or 0) == 0
        s["approvals"] = int(s.get("approvals") or 0) + 1
        got = refs.on_payment_approved(state, sid, first)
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
        if got:
            ref_id, bal = got
            try:
                await ctx.bot.send_message(int(ref_id), f"<b>+{fmt.naira(refs.reward())} referral reward.</b> A friend "
                                                        f"you invited just subscribed. Balance: <b>{fmt.naira(bal)}</b>.",
                                           reply_markup=KB([[B("Refer & earn", callback_data="s:ref")]]), **HTML)
            except Exception as e:  # noqa: BLE001
                log.warning("referral notify failed: %s", type(e).__name__)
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


async def _ref_button(q, ctx, state, chat_id, what, arg):
    mid = q.message.message_id
    drafts = _drafts(ctx)
    if what == "ref":
        await q.answer()
        drafts.pop(chat_id, None)
        return await _show(ctx.bot, chat_id, mid, *ref_view(state, chat_id, bot_username(ctx.bot)))
    if what == "wd":
        await q.answer()
        drafts.pop(chat_id, None)
        return await _show(ctx.bot, chat_id, mid, *withdraw_start_view(state, chat_id))
    if what == "wdx":
        await q.answer("Cancelled")
        drafts.pop(chat_id, None)
        return await _show(ctx.bot, chat_id, mid, *ref_view(state, chat_id, bot_username(ctx.bot)))
    why = refs.can_withdraw(state, chat_id)
    if why:
        drafts.pop(chat_id, None)
        await q.answer(why[:190], show_alert=True)
        return await _show(ctx.bot, chat_id, mid, *ref_view(state, chat_id, bot_username(ctx.bot)))
    cancel = KB([[B("Cancel", callback_data="s:wdx")]])
    if what == "wdm" and arg == "ngn":
        await q.answer()
        drafts[chat_id] = {"method": "ngn", "step": "input"}
        return await _show(ctx.bot, chat_id, mid,
                           "<b>Naira withdrawal</b>\nSend your bank name, account number and account name in one "
                           "message, separated by commas.\nExample: <code>Opay, 0123456789, Ada Obi</code>", cancel)
    if what == "wdm" and arg == "usd":
        await q.answer()
        drafts[chat_id] = {"method": "usd", "step": "network"}
        return await _show(ctx.bot, chat_id, mid, "<b>USDT withdrawal</b>\nWhich network is your USDT address on?",
                           KB([[B(n, callback_data=f"s:wdn:{n}") for n in refs.NETWORKS],
                               [B("Cancel", callback_data="s:wdx")]]))
    if what == "wdn" and arg in refs.NETWORKS:
        await q.answer()
        drafts[chat_id] = {"method": "usd", "network": arg, "step": "input"}
        return await _show(ctx.bot, chat_id, mid,
                           f"<b>USDT on {arg}</b>\nPaste your USDT address on the {arg} network.\n"
                           "<i>Check it twice: money sent to a wrong address or network can't be recovered.</i>",
                           cancel)
    if what == "wdc":
        d = drafts.get(chat_id)
        if not d or d.get("step") != "confirm":
            await q.answer("That request expired. Start again.", show_alert=True)
            return await _show(ctx.bot, chat_id, mid, *withdraw_start_view(state, chat_id))
        try:
            req = refs.make_request(state, chat_id, d["method"], d["details"])
        except ValueError as e:
            await q.answer(str(e)[:190], show_alert=True)
            return
        drafts.pop(chat_id, None)
        await state.save()
        await q.answer("Request sent")
        await _show(ctx.bot, chat_id, mid,
                    f"<b>Withdrawal requested</b>\n{fmt.naira(req['ngn'])} (≈ {fmt.usd(req['usd'])}) · "
                    f"{esc(refs.details_text(req))}\n\n<i>You'll get a message here once the admin has paid it.</i>",
                    KB([[B("Back", callback_data="s:ref")]]))
        if state.owner is not None:
            s = rec(state, chat_id)
            try:
                await ctx.bot.send_message(
                    state.owner, "<b>Referral withdrawal request</b>\n"
                                 f"{who(s, chat_id)}\n"
                                 f"Amount: <b>{fmt.naira(req['ngn'])}</b> (≈ {fmt.usd(req['usd'])} at "
                                 f"₦{req['rate']:,.0f}/$)\n"
                                 f"Method: {esc(refs.details_text(req))}\n\n"
                                 "<i>Send the money yourself, then tap Mark paid.</i>",
                    reply_markup=KB([[B("Mark paid", callback_data=f"s:wp:{chat_id}"),
                                      B("Reject", callback_data=f"s:wr:{chat_id}")]]), **HTML)
            except Exception as e:  # noqa: BLE001
                log.warning("owner withdraw notify failed: %s", type(e).__name__)
        return
    await q.answer()


async def _decide_withdraw(q, ctx, state, what, sid):
    if not sid.lstrip("-").isdigit():
        await q.answer()
        return
    s = subs(state).get(sid) or {}
    try:
        if what == "wp":
            req, bal = refs.mark_paid(state, sid)
        else:
            req, bal = refs.reject(state, sid), refs.balance(state, sid)
    except ValueError as e:
        await q.answer(str(e)[:190], show_alert=True)
        return
    await state.save()
    await q.answer("Marked paid" if what == "wp" else "Rejected")
    await q.edit_message_text(f"{'Paid' if what == 'wp' else 'Rejected'}: {who(s, sid)} · {fmt.naira(req['ngn'])} · "
                              f"{esc(refs.details_text(req))}", **HTML)
    msg = (f"<b>Withdrawal paid.</b> {fmt.naira(req['ngn'])} was sent to {esc(refs.details_text(req))}. "
           f"Balance now <b>{fmt.naira(bal)}</b>." if what == "wp" else
           "<b>Withdrawal not processed.</b> Your balance is unchanged. Check your payment details and request "
           "again, or message the admin.")
    try:
        await ctx.bot.send_message(int(sid), msg, reply_markup=KB([[B("Refer & earn", callback_data="s:ref")]]), **HTML)
    except Exception as e:  # noqa: BLE001
        log.warning("withdraw notify failed: %s", type(e).__name__)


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
    owed = refs.owed(state)
    lines += ["", f"<b>Referral balances owed</b> · {fmt.naira(refs.reward())} per friend who pays"]
    if owed:
        for k, a, bal in owed:
            v = subs(state).get(k) or {}
            req = refs.pending(state, k)
            lines.append(f"• {who(v, k)} · <b>{fmt.naira(bal)}</b> · {int(a.get('count') or 0)} referred"
                         + (f" · withdrawal asked: {esc(refs.details_text(req))}" if req else ""))
        lines.append(f"Total owed: <b>{fmt.naira(sum(b for _, _, b in owed))}</b>")
    else:
        lines.append("<i>Nothing owed.</i>")
    pay = (state.data.get("payinfo") or "").strip()
    lines += ["", "Payment details: " + (esc(pay) if pay else "<i>not set. Use /payinfo</i>"),
              "", "<i>/grant id [days] · /revoke id · /payinfo bank, account no, name · /payout id [amount]</i>"]
    return "\n".join(lines)


async def on_published(bot, state, scanner, deal) -> int:
    """The owner published a play: push it to every active member (split for their bank). Non-members get at most
    one locked teaser a day. Returns how many members were sent the play."""
    rate, live = scanner.fx
    sent = 0
    now = time.time()
    for sid, s in list(subs(state).items()):
        if state.owner is not None and str(sid) == str(state.owner):
            continue
        if not active(state, sid):
            if now - float(s.get("teased") or 0) < 86400:
                continue
            s["teased"] = now
            try:
                await bot.send_message(int(sid), "<b>A new play just went live.</b>\n"
                                                 "<i>Locked. Members see exactly what to do, sized for their bankroll.</i>",
                                       reply_markup=KB([[B(f"Subscribe · {price()}", callback_data="s:sub")]]), **HTML)
            except Exception as e:  # noqa: BLE001
                log.warning("teaser failed: %s", type(e).__name__)
            continue
        text = fmt.sport_text(deal, float(s.get("bank") or DEFAULT_BANK), rate, live)
        try:
            await bot.send_message(int(sid), "🔔 <b>New play</b>\n\n" + text,
                                   reply_markup=KB([[B("All plays", callback_data="s:deals")]]), **HTML)
            sent += 1
        except Exception as e:  # noqa: BLE001
            log.warning("sub alert failed: %s", type(e).__name__)
    await state.save()
    return sent
