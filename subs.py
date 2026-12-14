"""Paid subscribers: they only see sports deals (% return + stake split for their own bank) and bet on their own
accounts. No admin, sources, recap or scans. Members pay with Telegram Stars (stars.py); days are granted only on
successful_payment. The older USDT (BEP20) flow (pay.py) is hidden unless the owner turns it on with /usdt on.
The bot never holds or moves anyone's money outside Telegram's own Stars checkout."""
from __future__ import annotations

import logging
import os
import time
from datetime import datetime, timezone
from html import escape as esc

from telegram import CopyTextButton, InlineKeyboardButton as B, InlineKeyboardMarkup as KB, WebAppInfo
from telegram.constants import ParseMode

import config
import fmt
import pay
import plays
import preview
import refs
import stars

log = logging.getLogger("subs")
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


def price(state=None) -> str:
    """Short 'from' price for buttons: 'from 540 Stars' (or 'from 6.99 USDT' when the owner turned USDT on)."""
    if state is None:
        return f"from {stars.stars(min(stars.base_price(v) for v in stars.DEFAULT_PLANS.values()))}"
    if stars.usdt_on(state):
        return f"from {pay.usdt(pay.cheapest(state))} USDT"
    return f"from {stars.stars(stars.cheapest(state))}"


def method(state) -> str:
    return "USDT" if stars.usdt_on(state) else "Telegram Stars"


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
                         [B("My stats", callback_data="s:stats"), B("Refer & earn", callback_data="s:ref")]])
    pend = s.get("pending") and time.time() - s["pending"] < 3 * 86400
    text = (f"<b>{esc(config.BRAND)}</b>\n<i>{pitch()}</i>\n\n"
            "<b>How it works</b>\n" + preview.steps_text() + "\n\n"
            + preview.example_text(preview.example(state)) + "\n\n"
            + preview.locked_text(preview.locked(state, scanner)) + "\n\n"
            f"Membership <b>{price(state)}</b>, paid with {method(state)}. Subscribe to unlock every play.\n"
            f"<i>{refs.pitch()}</i>\n"
            + ("\n<b>Payment sent, waiting for confirmation.</b> You'll get a message here once it's confirmed.\n" if pend else "")
            + "\n" + risk())
    rows = [[B(f"Subscribe · {price(state)}", callback_data="s:sub")]]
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
    code = refs.code_for(state, chat_id)
    lk = refs.link(username, code)
    act = active(state, chat_id)
    req = refs.pending(state, chat_id)
    lines = ["<b>Refer & earn</b>", f"<i>{refs.pitch()}</i>", ""]
    lines += (["Your link:", f"<code>{esc(lk)}</code>", ""] if lk else
              [f"Your referral code: <code>ref_{code}</code>", ""])
    lines += [f"Referrals: <b>{int(a.get('count') or 0)}</b>",
              f"Earned: <b>{fmt.naira(float(a.get('earned') or 0))}</b>",
              f"Paid out: <b>{fmt.naira(float(a.get('paid') or 0))}</b>",
              f"Balance: <b>{fmt.naira(bal)}</b> (≈ {fmt.usd(refs.to_usd(bal))})"]
    if not act and bal > 0:
        lines += ["", f"<b>Renew to unlock {fmt.naira(bal)}.</b>"]
    if req:
        lines += ["", f"<b>Withdrawal waiting:</b> {fmt.naira(req['ngn'])} · {esc(refs.details_text(req))}"]
    lines += ["", "<i>A referral counts when your friend's first payment is confirmed. "
                  f"Withdraw from {fmt.naira(refs.min_withdraw())}, to a Nigerian bank or as USDT, while your "
                  "membership is active. If it lapses, your balance is kept: renew to unlock it. "
                  "Payouts are sent by hand by the admin.</i>"]
    rows = []
    if lk:
        rows.append([B("Share my link", url=refs.share_url(lk))])
    rows.append([B("Withdraw", callback_data="s:wd")] if act else [B(f"Renew to unlock · {price(state)}", callback_data="s:sub")])
    rows.append([B("Back", callback_data="s:home")])
    return "\n".join(lines), KB(rows)


def withdraw_start_view(state, chat_id):
    why = refs.can_withdraw(state, chat_id, active(state, chat_id))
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
    return fmt.sport_text(deal, bank, rate, live), KB([[B("I placed this", callback_data=f"s:pl:{deal.num}")],
                                                       [B("Back to plays", callback_data="s:deals")]])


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
    referrer = refs.parse_payload(getattr(ctx, "args", None), state)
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
    await state.save()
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
    raw = (update.effective_message.text or "").strip()
    sup = ctx.application.bot_data.get("await_support", set())
    if chat_id in sup and raw and not raw.startswith("/"):
        sup.discard(chat_id)
        await forward_support(ctx.bot, state, update.effective_user, chat_id, raw)
        return True
    if pay.valid_hash(raw) and stars.usdt_on(state):
        ctx.application.bot_data.get("await_hash", set()).discard(chat_id)
        await handle_hash(ctx.bot, state, chat_id, raw)
        return True
    import members
    if await members.on_text(update, ctx, state, scanner):
        return True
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
    if what in OWNER_ACTIONS:          # owner-only approvals, refused by role for anyone else
        if state.owner is None or chat_id != state.owner:
            await q.answer("Not allowed.", show_alert=True)
            return
        if what in ("wp", "wr"):
            return await _decide_withdraw(q, ctx, state, what, parts[2] if len(parts) > 2 else "")
        if what in ("asg", "ign"):
            return await _decide_unmatched(q, ctx, state, what, parts[2:])
        return await _decide(q, ctx, state, what, parts[2] if len(parts) > 2 else "", parts[3] if len(parts) > 3 else "")
    s = rec(state, chat_id, update.effective_user)
    if what in ("ref", "wd", "wdm", "wdn", "wdc", "wdx"):
        return await _ref_button(q, ctx, state, chat_id, what, parts[2] if len(parts) > 2 else "")
    if what == "home":
        await q.answer()
        ctx.application.bot_data.get("await_sub_bank", set()).discard(chat_id)
        return await _show(ctx.bot, chat_id, q.message.message_id, *home_view(state, scanner, chat_id))
    if what == "sub":
        await q.answer()
        return await _show(ctx.bot, chat_id, q.message.message_id, *plans_view(state, chat_id))
    if what == "terms":
        await q.answer()
        return await _show(ctx.bot, chat_id, q.message.message_id, *terms_view(state, chat_id))
    if what == "terms_ok":
        stars.accept(s)
        await state.save()
        await q.answer("Terms accepted")
        return await _show(ctx.bot, chat_id, q.message.message_id, *plans_view(state, chat_id))
    if what == "star":
        k = parts[2] if len(parts) > 2 else ""
        if k not in stars.DEFAULT_PLANS or not stars.accepted(s):
            await q.answer()
            return await _show(ctx.bot, chat_id, q.message.message_id, *plans_view(state, chat_id))
        try:
            await send_star_invoice(ctx.bot, state, chat_id, k)
            await q.answer()
        except Exception as e:  # noqa: BLE001
            log.warning("send invoice failed: %s", type(e).__name__)
            await q.answer("Couldn't open the payment. Try again in a moment.", show_alert=True)
        return
    if what in ("plan", "paid") and not stars.usdt_on(state):
        await q.answer()
        return await _show(ctx.bot, chat_id, q.message.message_id, *plans_view(state, chat_id))
    if what == "plan":
        k = parts[2] if len(parts) > 2 else ""
        if k not in pay.DEFAULT_PLANS or not pay.address(state):
            await q.answer()
            return await _show(ctx.bot, chat_id, q.message.message_id, *plans_view(state, chat_id))
        try:
            inv = pay.open_invoice(state, chat_id, k, s)
        except RuntimeError as e:
            await q.answer(str(e)[:190], show_alert=True)
            return
        inv["loyal"] = pay.loyal(state, s)
        await state.save()
        await q.answer()
        _poke(ctx)
        return await _show(ctx.bot, chat_id, q.message.message_id, *invoice_view(state, chat_id, inv))
    if what == "paid":
        inv = pay.invoice(state, chat_id, grace=True)
        await q.answer("Checking the chain…" if inv else "")
        ctx.application.bot_data.setdefault("await_hash", set()).add(chat_id)
        _poke(ctx)
        if not inv:
            return await _show(ctx.bot, chat_id, q.message.message_id, *plans_view(state, chat_id))
        return await _show(ctx.bot, chat_id, q.message.message_id,
                           f"<b>Watching for {inv['amount']} USDT.</b>\nYou'll get a message here as soon as it "
                           f"has {pay.CONFIRMATIONS} confirmations, usually within a couple of minutes.\n\n"
                           "<i>Sent a different amount, or the reservation ran out? Paste your transaction hash "
                           "(starts with 0x) here and we'll check it.</i>",
                           KB([[B("Back", callback_data="s:home")]]))
    if what == "nstop":
        s["nudge_off"] = True
        await state.save()
        await q.answer("Done. No more reminders.")
        return await _show(ctx.bot, chat_id, q.message.message_id, *home_view(state, scanner, chat_id))
    if what in ("pl", "pls"):
        import members
        return await members.placed_button(q, ctx, state, scanner, chat_id, what, parts[2] if len(parts) > 2 else "")
    if not active(state, chat_id):
        await q.answer("Your access has ended. Subscribe to see deals.", show_alert=True)
        return await _show(ctx.bot, chat_id, q.message.message_id, *home_view(state, scanner, chat_id))
    if what == "stats":
        import members
        await q.answer()
        return await _show(ctx.bot, chat_id, q.message.message_id, members.stats_text(state, chat_id),
                           KB([[B("Back", callback_data="s:home")]]))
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


async def _decide(q, ctx, state, what, sid, plan=""):
    if not sid.lstrip("-").isdigit():
        await q.answer()
        return
    s = subs(state).get(sid)
    if s is None:
        await q.answer("Unknown user.", show_alert=True)
        return
    ptx = s.get("pending_tx") or {}
    if what in ("ok", "ext"):
        plan = plan if plan in pay.DEFAULT_PLANS else ptx.get("plan") or "2weeks"
        tx = ptx.get("tx")
        if tx and pay.used(state, tx):
            s.pop("pending_tx", None)
            await state.save()
            await q.answer("That transaction was already used.", show_alert=True)
            await q.edit_message_text(f"Not granted: {who(s, sid)}'s transaction was already used.", **HTML)
            return
        until = await paid(ctx.bot, state, int(sid), plan, tx=tx, units=int(ptx.get("units") or 0) or None, via="owner")
        await q.answer("Approved")
        await q.edit_message_text(f"Approved: {who(s, sid)} · {esc(pay.plans(state)[plan]['name'])} until "
                                  f"{until_text(until)}.", **HTML)
    else:
        s["pending"] = 0
        s.pop("pending_tx", None)
        await state.save()
        await q.answer("Rejected")
        await q.edit_message_text(f"Rejected: {who(s, sid)}.", **HTML)
        try:
            await ctx.bot.send_message(int(sid), "We couldn't confirm your payment. If you did pay, paste the "
                                                 "transaction hash here again or contact the admin.",
                                       reply_markup=KB([[B("Subscribe", callback_data="s:sub")]]), **HTML)
        except Exception as e:  # noqa: BLE001
            log.warning("sub notify failed: %s", type(e).__name__)


async def _ref_button(q, ctx, state, chat_id, what, arg):
    mid = q.message.message_id
    drafts = _drafts(ctx)
    if what == "ref":
        await q.answer()
        drafts.pop(chat_id, None)
        view = ref_view(state, chat_id, bot_username(ctx.bot))
        await state.save()
        return await _show(ctx.bot, chat_id, mid, *view)
    if what == "wd":
        await q.answer()
        drafts.pop(chat_id, None)
        return await _show(ctx.bot, chat_id, mid, *withdraw_start_view(state, chat_id))
    if what == "wdx":
        await q.answer("Cancelled")
        drafts.pop(chat_id, None)
        return await _show(ctx.bot, chat_id, mid, *ref_view(state, chat_id, bot_username(ctx.bot)))
    why = refs.can_withdraw(state, chat_id, active(state, chat_id))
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
            req = refs.make_request(state, chat_id, d["method"], d["details"], active=active(state, chat_id))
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
    lines = [f"<b>Subscribers</b> · {len(act)} active",
             " · ".join(stars.plan_label(state, k) for k in stars.PLAN_ORDER),
             f"Revenue, last 7 days: <b>{stars.stars(stars.revenue(state, 7))}</b> · 30 days: "
             f"<b>{stars.stars(stars.revenue(state, 30))}</b>"
             + (f" · USDT 30 d: {pay.usdt(revenue(state, 30))}" if stars.usdt_on(state) or revenue(state, 30) else ""),
             ""]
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
    addr = pay.address(state)
    lines += ["", "USDT checkout: " + ("<b>on</b>" if stars.usdt_on(state) else "off (Stars only)")
              + (" · address " + (f"<code>{addr}</code>" if addr else "<i>not set</i>") if stars.usdt_on(state) else ""),
              "", "<i>/grant id [days] · /revoke id · /price · /promo · /loyalty · /refund charge_id · /usdt on|off · "
                  "/payout id [amount]</i>"]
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
                                       reply_markup=KB([[B(f"Subscribe · {price(state)}", callback_data="s:sub")]]), **HTML)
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


# ---------- USDT (BEP20) payments ----------

OWNER_ACTIONS = ("ok", "no", "ext", "wp", "wr", "asg", "ign")
WARN = ("<b>BEP20 / BSC network only.</b> Sending USDT on any other network (TRC20, ERC20, ...) or another coin "
        "loses the funds.")


def _poke(ctx):
    """Ask the payment poller to check the chain now (it also runs every minute while invoices are open)."""
    ev = ctx.application.bot_data.get("pay_wake")
    if ev is not None:
        ev.set()


def terms_view(state, chat_id):
    s = rec(state, chat_id)
    text = stars.TERMS + ("\n\n<i>You accepted these terms.</i>" if stars.accepted(s) else
                          "\n\nTap <b>I accept</b> to continue to the plans.")
    rows = [] if stars.accepted(s) else [[B("I accept", callback_data="s:terms_ok")]]
    rows.append([B("Back", callback_data="s:home")])
    return text, KB(rows)


def stars_plans_view(state, chat_id):
    s = rec(state, chat_id)
    if not stars.accepted(s):
        return terms_view(state, chat_id)
    lines = ["<b>Choose your plan</b>", ""]
    lines += [f"• {stars.plan_label(state, k, s)}" for k in stars.PLAN_ORDER]
    if pay.loyal(state, s) and stars.loyalty_off(state) > 0:
        lines += ["", f"<i>Thanks for staying with us: your next renewal is {stars.stars(stars.loyalty_off(state))} "
                      "cheaper.</i>"]
    lines += ["", "Pay with <b>Telegram Stars</b>, right here in Telegram. Access starts the moment the payment "
                  "goes through.", "", "<i>Terms: /terms · Payment help: /paysupport</i>", "", risk()]
    rows = [[B(stars.button_label(state, k, s), callback_data=f"s:star:{k}")] for k in stars.PLAN_ORDER]
    rows.append([B("Back", callback_data="s:home")])
    return "\n".join(lines), KB(rows)


def plans_view(state, chat_id):
    if not stars.usdt_on(state):
        return stars_plans_view(state, chat_id)
    s = rec(state, chat_id)
    addr = pay.address(state)
    if not addr:
        return ("<b>Subscribe</b>\n\nPayments are being set up. Please check back soon.\n\n" + risk(),
                KB([[B("Back", callback_data="s:home")]]))
    lines = ["<b>Choose your plan</b>", ""]
    lines += [f"• {pay.plan_label(state, k, s)}" for k in pay.PLAN_ORDER]
    if pay.loyal(state, s):
        lines += ["", f"<i>Thanks for staying with us: your next renewal is {pay.usdt(pay.loyalty(state)['off'])} "
                      "USDT cheaper.</i>"]
    lines += ["", "Pay in <b>USDT</b> on BNB Smart Chain (<b>BEP20</b>). Your access starts automatically once the "
                  "payment confirms.", "", WARN, "", risk()]
    rows = [[B(pay.plan_label(state, k, s, html=False).replace("~", ""), callback_data=f"s:plan:{k}")]
            for k in pay.PLAN_ORDER]
    rows.append([B("Back", callback_data="s:home")])
    return "\n".join(lines), KB(rows)


def invoice_view(state, chat_id, inv):
    addr = pay.address(state)
    pl = pay.plans(state)[inv["plan"]]
    exp = until_text(float(inv["exp"]))
    text = (f"<b>{esc(pl['name'])} · {pay.usdt(inv['price'])} USDT</b>\n\n"
            f"Send exactly <code>{inv['amount']}</code> USDT\n"
            f"To: <code>{addr}</code>\n"
            "Network: <b>BEP20 / BSC only</b>\n\n"
            f"{WARN}\n\n"
            f"The exact amount identifies your payment. It's reserved for you until <b>{exp}</b> (30 min); "
            f"access starts by itself once it has {pay.CONFIRMATIONS} confirmations.\n\n"
            "<i>Paid a different amount? Paste your transaction hash here.</i>")
    return text, KB([[B("Copy amount", copy_text=CopyTextButton(inv["amount"])),
                      B("Copy address", copy_text=CopyTextButton(addr))],
                     [B("I've sent it", callback_data="s:paid")],
                     [B("Change plan", callback_data="s:sub")]])


async def _send(bot, chat_id, text, markup=None):
    try:
        await bot.send_message(int(chat_id), text, reply_markup=markup, **HTML)
    except Exception as e:  # noqa: BLE001
        log.warning("send failed: %s", type(e).__name__)


async def paid(bot, state, chat_id, plan: str, *, tx: str | None = None, units: int | None = None,
               via: str = "auto", loyal_used: bool | None = None, now: float | None = None,
               star_amount: int | None = None, charge: str | None = None, days: float | None = None) -> float:
    """A payment is confirmed (on-chain, pasted hash, or the owner): grant the plan, keep the loyalty streak,
    pay the referral reward on a first payment, and tell the member, the owner and the referrer."""
    now = now or time.time()
    s = rec(state, chat_id)
    sid = str(chat_id)
    if loyal_used is None:
        loyal_used = pay.loyal(state, s)
    first = int(s.get("approvals") or 0) == 0
    s["approvals"] = int(s.get("approvals") or 0) + 1
    was_active = float(s.get("until") or 0) > now
    s["streak"] = 0 if loyal_used else (int(s.get("streak") or 0) + 1 if was_active else 1)
    s.pop("pending_tx", None)
    s.pop("nudged", None)
    got = refs.on_payment_approved(state, sid, first, now)
    pl = stars.plans(state)[plan] if charge else pay.plans(state)[plan]
    if charge:
        pass                                   # recorded in state["stars"]["charges"] before this call
    elif tx:
        pay.mark_used(state, tx, chat_id, plan, via, now)
        if units:
            pay.p(state)["used"][tx.lower()]["usdt"] = round(units / pay.UNIT, 4)
    else:
        log_ = pay.p(state).setdefault("manual", [])
        log_.append({"chat": sid, "plan": plan, "at": int(now), "usdt": pay.price_for(state, plan)})
        del log_[:-200]
    pay.p(state)["inv"].pop(sid, None)
    until = await grant(state, chat_id, days if days is not None else pl["days"], now)
    await _send(bot, chat_id, f"<b>Payment confirmed.</b> {esc(pl['name'])} plan: you have access until "
                              f"<b>{until_text(until)}</b>. New plays arrive here automatically.",
                KB([[B("Plays", callback_data="s:deals"), B("Set my bank", callback_data="s:bank")]]))
    if state.owner is not None and via != "owner":
        amt = (stars.stars(star_amount) if star_amount else
               f"{pay.usdt(units / pay.UNIT)} USDT" if units else esc(pl["name"]))
        how = {"auto": "matched automatically", "hash": "verified from the pasted tx hash",
               "assign": "assigned by you", "stars": "Telegram Stars"}.get(via, via)
        await _send(bot, state.owner, f"<b>New payment</b> · {who(s, sid)} · {amt} · {esc(pl['name'])} ({how}). "
                                      f"Access until {until_text(until)}."
                                      + (f"\n<a href=\"{pay.scan_url(tx)}\">View on BscScan</a>" if tx else "")
                                      + (f"\nCharge id: <code>{esc(charge)}</code> (for /refund)" if charge else ""))
    if got:
        ref_id, bal = got
        await _send(bot, ref_id, f"<b>+{fmt.naira(refs.reward())} referral reward.</b> A friend you invited just "
                                 f"subscribed. Balance: <b>{fmt.naira(bal)}</b>.",
                    KB([[B("Refer & earn", callback_data="s:ref")]]))
    return until


async def handle_hash(bot, state, chat_id, raw: str, rpc=None) -> str:
    """Member pasted a tx hash. Verify it on BSC; on failure or no RPC, send it to the owner. Returns an outcome tag."""
    tx = pay.valid_hash(raw)
    if not tx:
        return "invalid"
    s = rec(state, chat_id)
    if pay.used(state, tx):
        await _send(bot, chat_id, "That transaction has already been used for a membership. If you think that's "
                                  "wrong, contact the admin.")
        return "reused"
    addr = pay.address(state)
    rpc = rpc if rpc is not None else pay.Rpc()
    units, why = 0, "automatic check unavailable"
    if addr and rpc.enabled:
        try:
            head = await rpc.head()
            units, why = pay.check_receipt(await rpc.receipt(tx), head, addr)
        except Exception as e:  # noqa: BLE001
            units, why = 0, f"check failed ({type(e).__name__})"
    if units:
        inv = pay.invoice(state, chat_id, grace=True)
        plan = pay.plan_for_amount(state, units, s, prefer=inv["plan"] if inv else None)
        if plan is None:
            await _send(bot, chat_id, f"That payment is {pay.usdt(units / pay.UNIT)} USDT, below the cheapest plan "
                                      f"({pay.usdt(pay.cheapest(state))} USDT), so it can't unlock access. "
                                      "Contact the admin to sort it out.")
            return "underpaid"
        await paid(bot, state, chat_id, plan, tx=tx, units=units, via="hash",
                   loyal_used=bool(inv.get("loyal")) if inv else None)
        return "granted"
    if why.startswith("waiting"):
        await _send(bot, chat_id, f"Found it, but it needs {pay.CONFIRMATIONS} confirmations. "
                                  "Paste the hash again in a minute.")
        return "wait"
    s["pending"] = time.time()
    inv = pay.invoice(state, chat_id, grace=True)
    s["pending_tx"] = {"tx": tx, "plan": inv["plan"] if inv else "2weeks", "at": time.time()}
    await state.save()
    await _send(bot, chat_id, "Thanks. We couldn't verify it automatically, so the admin will check it and you'll "
                              "get a message here.")
    if state.owner is not None:
        rows = [[B(f"Approve {pay.plans(state)[k]['name']}", callback_data=f"s:ok:{chat_id}:{k}") for k in pay.PLAN_ORDER],
                [B("Reject", callback_data=f"s:no:{chat_id}")]]
        await _send(bot, state.owner, f"<b>Payment to check</b> · {who(s, chat_id)}\nTx: <code>{tx}</code>\n"
                                      f"Reason: {esc(why)}\n<a href=\"{pay.scan_url(tx)}\">Open on BscScan</a>",
                    KB(rows))
    return "owner"


def _recent_invoice_holders(state, now=None, limit=4):
    now = now or time.time()
    items = [(k, v) for k, v in pay.p(state)["inv"].items() if float(v["at"]) > now - 6 * 3600]
    return sorted(items, key=lambda kv: -float(kv[1]["at"]))[:limit]


async def process_poll(bot, state, rpc, now: float | None = None) -> dict:
    """One poller tick: grant matched invoices, report unmatched payments to the owner."""
    grants, unmatched = await pay.poll(state, rpc, now)
    for chat_id, plan, t in grants:
        await paid(bot, state, chat_id, plan, tx=t["tx"], units=t["units"], via="auto", loyal_used=t.get("loyal"), now=now)
    for t in unmatched:
        sid = pay.add_unmatched(state, t, now)
        if state.owner is None:
            continue
        rows = [[B(f"Assign to {(subs(state).get(k) or {}).get('name') or 'user'} ({pay.plans(state)[v['plan']]['name']})",
                   callback_data=f"s:asg:{k}:{sid}")] for k, v in _recent_invoice_holders(state, now)]
        rows.append([B("Ignore", callback_data=f"s:ign:{sid}")])
        await _send(bot, state.owner, f"<b>Unmatched USDT payment</b> · {pay.usdt(t['units'] / pay.UNIT)} USDT from "
                                      f"<code>{t['from']}</code>\nNo open invoice has that exact amount. Assign it "
                                      f"or ignore it (/assign {sid} user_id [plan]).\n"
                                      f"<a href=\"{pay.scan_url(t['tx'])}\">View on BscScan</a>", KB(rows))
    if grants or unmatched:
        await state.save()
    return {"granted": len(grants), "unmatched": len(unmatched)}


async def assign(bot, state, sid: str, chat_id, plan: str | None = None) -> float:
    u = pay.p(state)["unm"].get(sid)
    if not u:
        raise ValueError("unknown or already handled payment")
    if pay.used(state, u["tx"]):
        pay.p(state)["unm"].pop(sid, None)
        raise ValueError("that transaction was already used")
    units = int(u["units"])
    s = rec(state, chat_id)
    plan = plan if plan in pay.DEFAULT_PLANS else pay.plan_for_amount(state, units, s) or "2weeks"
    pay.p(state)["unm"].pop(sid, None)
    return await paid(bot, state, chat_id, plan, tx=u["tx"], units=units, via="assign")


async def _decide_unmatched(q, ctx, state, what, args):
    if what == "ign":
        sid = args[0] if args else ""
        u = pay.p(state)["unm"].pop(sid, None)
        if u:
            pay.mark_used(state, u["tx"], "", "", "ignored")
            await state.save()
        await q.answer("Ignored")
        await q.edit_message_text("Ignored that payment.", **HTML)
        return
    uid, sid = (args + ["", ""])[:2]
    try:
        until = await assign(ctx.bot, state, sid, int(uid))
    except (ValueError, TypeError) as e:
        await q.answer(str(e)[:190], show_alert=True)
        return
    await q.answer("Assigned")
    await q.edit_message_text(f"Assigned to {who(rec(state, uid), uid)}, access until {until_text(until)}.", **HTML)


async def payments_loop(bot, state, wake, rpc=None):
    """Background: every 60 s while an invoice is open (else every 10 min), read the chain; also lapse nudges."""
    import asyncio
    import members
    rpc = rpc if rpc is not None else pay.Rpc()
    while True:
        try:
            if pay.address(state) and rpc.enabled:
                await process_poll(bot, state, rpc)
                state.data.setdefault("pay", {})["poll_at"] = int(time.time())
        except Exception as e:  # noqa: BLE001
            log.warning("payment poll failed: %s", str(e)[:120])
            state.data.setdefault("pay", {})["poll_err"] = f"{int(time.time())} {str(e)[:120]}"
        try:
            if await members.nudge_tick(bot, state):
                await state.save()
        except Exception as e:  # noqa: BLE001
            log.warning("nudges failed: %s", type(e).__name__)
        try:
            await asyncio.wait_for(wake.wait(), timeout=60 if pay.pending_any(state) else 600)
        except asyncio.TimeoutError:
            pass
        wake.clear()


def revenue(state, days: int, now: float | None = None) -> float:
    """USDT received in the last N days: verified transfers plus owner-approved payments without a tx."""
    now = now or time.time()
    d = pay.p(state)
    tot = sum(float(v.get("usdt") or 0) for v in d["used"].values() if now - float(v.get("at") or 0) <= days * 86400)
    tot += sum(float(v.get("usdt") or 0) for v in d.get("manual") or [] if now - float(v.get("at") or 0) <= days * 86400)
    return round(tot, 2)


# ---------- Telegram Stars ----------

async def send_star_invoice(bot, state, chat_id, plan: str):
    from telegram import LabeledPrice
    s = rec(state, chat_id)
    inv = stars.new_invoice(state, chat_id, plan, s)
    await state.save()
    return await bot.send_invoice(chat_id=int(chat_id), title=inv["title"], description=inv["description"],
                                  payload=inv["payload"], provider_token="", currency=stars.CURRENCY,
                                  prices=[LabeledPrice(inv["label"], inv["amount"])])


async def star_invoice_link(bot, state, chat_id, plan: str) -> str:
    """For the Mini App (WebApp.openInvoice)."""
    from telegram import LabeledPrice
    s = rec(state, chat_id)
    inv = stars.new_invoice(state, chat_id, plan, s)
    await state.save()
    return await bot.create_invoice_link(title=inv["title"], description=inv["description"], payload=inv["payload"],
                                         provider_token="", currency=stars.CURRENCY,
                                         prices=[LabeledPrice(inv["label"], inv["amount"])])


async def on_precheckout(update, ctx, state):
    """Answer within 10 s: pure checks against state, no network before answering."""
    q = update.pre_checkout_query
    s = subs(state).get(str(q.from_user.id))
    why = stars.check_precheckout(state, q.from_user.id, q.invoice_payload, q.currency, q.total_amount, s)
    if why:
        await q.answer(ok=False, error_message=why)
    else:
        await q.answer(ok=True)


async def on_successful_payment(update, ctx, state) -> bool:
    """Grant days once per telegram_payment_charge_id. Returns True when this call granted them."""
    msg = update.effective_message
    sp = msg.successful_payment
    chat_id = msg.chat_id
    if sp.currency != stars.CURRENCY:
        return False
    e, new = stars.record_charge(state, sp.telegram_payment_charge_id, chat_id, sp.invoice_payload,
                                 sp.total_amount)
    if not new:
        log.info("duplicate successful_payment ignored")
        return False
    rec(state, chat_id, update.effective_user)
    await state.save()                     # the charge is stored before anything else can fail
    await paid(ctx.bot, state, chat_id, e["plan"], via="stars", loyal_used=e.get("loyal"),
               star_amount=e["amount"], charge=sp.telegram_payment_charge_id, days=e["days"])
    return True


async def refund(bot, state, charge_id: str, now: float | None = None) -> dict:
    """Owner refund: refundStarPayment first; only when Telegram accepts it are the days revoked."""
    e = stars.find_charge(state, charge_id)
    if e is None:
        raise ValueError("unknown charge id")
    if e.get("refunded_at"):
        raise ValueError("already refunded")
    ok = await bot.refund_star_payment(user_id=int(e["chat"]), telegram_payment_charge_id=str(charge_id).strip())
    if not ok:
        raise ValueError("Telegram did not accept the refund")
    stars.mark_refunded(state, charge_id, now)
    s = rec(state, e["chat"])
    stars.revoke_days(s, e["days"], now)
    await state.save()
    await _send(bot, e["chat"], f"<b>Refund sent.</b> {stars.stars(e['amount'])} went back to your Telegram "
                                f"balance and the {e['days']} days from that payment were removed.")
    return e


async def forward_support(bot, state, user, chat_id, text: str):
    s = rec(state, chat_id, user)
    if state.owner is not None:
        await _send(bot, state.owner, f"<b>Payment help</b> from {who(s, chat_id)}\n\n{esc(text[:1500])}\n\n"
                                      f"<i>Reply with /grant {chat_id} days or /refund charge_id. Recent charges: "
                                      + (", ".join(f"<code>{esc(k)}</code>" for k, v in stars.recent(state, 20)
                                                   if v.get("chat") == str(chat_id))[:600] or "none") + "</i>")
    await _send(bot, chat_id, "Thanks. Your message went to the team; you'll get a reply here.")
