"""Telegram side: owner-only commands, deal alerts with Split/Refresh buttons."""
from __future__ import annotations

import logging
import os
import time
from html import escape as esc

from telegram import BotCommand, BotCommandScopeChat, BotCommandScopeDefault, InlineKeyboardButton, MenuButtonCommands, InlineKeyboardMarkup, MenuButtonWebApp, Update, WebAppInfo

import config
from telegram.constants import ParseMode
from telegram.ext import (Application, CallbackQueryHandler, CommandHandler, ContextTypes, MessageHandler,
                          PreCheckoutQueryHandler, filters)

import fmt
import gh
import plays
import refs
import admin
import pay
import stars
import subs
from progress import LiveMessage, Progress
from state import mark_sent, should_alert

log = logging.getLogger("bot")

HELP = (
    f"<b>🔭 {config.BRAND} · commands</b>\n"
    "<i>Alerts only. It never places bets or trades.</i>\n\n"
    "<b>Scan</b>\n"
    "/scan · scan every source now\n"
    "/deals · open opportunities from the last scan\n"
    "/books · source status board\n\n"
    "<b>Money</b>\n"
    "/stake <code>50000 [#]</code> · split an amount across a deal\n"
    "/bank <code>70000</code> · naira bankroll for splits\n"
    "/min <code>2</code> · minimum sports margin %\n\n"
    "<b>Subscribers</b>\n"
    "/subs · who's paid, income, approvals, referral balances\n"
    "/price <code>2weeks|monthly stars</code> · /promo <code>monthly stars</code> or <code>off</code>\n"
    "/loyalty <code>stars|on|off</code> · /refund <code>charge_id</code> · refund Stars and remove the days\n"
    "/usdt <code>on|off</code> · show the old USDT checkout to members (default off)\n"
    "/grant <code>chat_id [days]</code> · /revoke <code>chat_id</code>\n"
    "/payout <code>chat_id [amount]</code> · mark a referral payout as sent\n"
    "/admin · admin panel · /stats · members, revenue, results\n\n"
    "<i>Auto-scans every 6 h: 01:00, 07:00, 13:00, 19:00 WAT.</i>"
)
COMMANDS = [("start", "Welcome card and quick actions"),
            ("scan", "Scan every source now, with live progress"),
            ("deals", "Open opportunities from the last scan"),
            ("stake", "Split an amount across a deal: /stake 50000 [#]"),
            ("bank", "Set your naira bankroll: /bank 70000"),
            ("min", "Minimum sports margin to alert: /min 1"),
            ("books", "Source status board"),
            ("subs", "Subscribers, income, approvals, referrals"),
            ("admin", "Admin panel"),
            ("price", "Plan price in Stars: /price 2weeks 540"),
            ("promo", "Promo price in Stars: /promo monthly 1000 or off"),
            ("loyalty", "Loyalty discount in Stars: /loyalty 75 | on | off"),
            ("refund", "Refund a Stars payment: /refund charge_id"),
            ("usdt", "USDT checkout for members: /usdt on | off"),
            ("grant", "Give access: /grant chat_id [days]"),
            ("revoke", "Remove access: /revoke chat_id"),
            ("payout", "Mark a referral payout sent: /payout chat_id [amount]"),
            ("help", "All commands")]
HTML = dict(parse_mode=ParseMode.HTML, disable_web_page_preview=True)
# Public bot profile. Set at startup only when SET_BOT_PROFILE=1 (so a manual edit in BotFather isn't overwritten).
DESCRIPTION = (f"{config.BRAND} spots rare opportunities in sports markets and sends you a clean, ready-to-use play: "
               "exactly what to do, sized for your bankroll.\n\n"
               f"Members only. You stay in full control: {config.BRAND} never places bets or holds your money. "
               "Like any market, edges carry risk.\n\nTap Start to join.")
SHORT_DESCRIPTION = "Sharp sports edges, delivered. You stay in control."


def welcome_text(state, scanner, owner_note: str = "") -> str:
    ls = scanner.last_scan or {}
    lines = [f"<b>🔭 {esc(config.BRAND)}</b>",
             "<i>Scans Nigerian sportsbooks and Stake boosts for arbitrage. "
             "Alerts only: you place the bets.</i>", ""]
    if owner_note:
        lines += [owner_note, ""]
    lines += [f"💰 Bank <code>{fmt.naira(float(state['bank']))}</code> · min margin <code>{float(state['min']):g}%</code>",
              f"🕒 Last scan: {last_scan_when(ls)}" + (f" · {ls.get('deals', 0)} open" if ls else ""),
              "", "<i>Tap below, or /help for every command.</i>"]
    return "\n".join(lines)


def app_url() -> str:
    return f"{config.PUBLIC_URL}/app" if config.PUBLIC_URL.startswith("https://") else ""


def app_button(label: str = "📱 Open the app") -> list:
    return [InlineKeyboardButton(label, web_app=WebAppInfo(url=app_url()))] if app_url() else []


def welcome_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(([app_button()] if app_url() else []) + [
        [InlineKeyboardButton("🔍 Scan now", callback_data="go:scan"),
         InlineKeyboardButton("📊 Deals", callback_data="go:deals")],
        [InlineKeyboardButton("💰 Set bank", callback_data="go:bank"),
         InlineKeyboardButton("📚 Sources", callback_data="go:books")],
        [InlineKeyboardButton("Admin", callback_data="a:home")]])


def last_scan_when(ls: dict) -> str:
    at = (ls or {}).get("at")
    if not at:
        return "never"
    try:
        from datetime import datetime
        return fmt.wat(datetime.fromisoformat(at))
    except (TypeError, ValueError):
        return esc(str(at))


def ctx_objs(ctx):
    bd = ctx.application.bot_data
    return bd["state"], bd["scanner"]


async def guard(update: Update, ctx) -> bool:
    state, _ = ctx_objs(ctx)
    chat = update.effective_chat
    if chat and state.owner is not None and chat.id == state.owner:
        return True
    if update.callback_query:
        await update.callback_query.answer("Private bot.", show_alert=True)
    elif update.effective_message:
        await update.effective_message.reply_text("That's an admin command. Tap /start to see your deals.")
    return False


def kb(deal, bank) -> InlineKeyboardMarkup | None:
    if deal.kind not in ("sport", "boost"):
        return None
    return InlineKeyboardMarkup([[InlineKeyboardButton(f"🧮 Recalculate {fmt.naira(bank)}", callback_data=f"split:{deal.num}"),
                                  InlineKeyboardButton("🔄 Check odds again", callback_data=f"ref:{deal.num}")]])


def bet_links_kb(deal, amt, scanner) -> InlineKeyboardMarkup | None:
    """One button per bet, in the order to place them, opening that match on the betting site."""
    if deal.kind not in ("sport", "boost"):
        return None
    rate, _ = scanner.fx
    sp = fmt.sport_split(deal, amt, rate)
    pairs = sorted(zip(deal.legs, sp.legs), key=lambda p: not p[0].rec.boosted)
    rows = []
    for i, (lg, s) in enumerate(pairs):
        r = lg.rec
        if not r.url:
            continue
        money = fmt.usd(s.stake) if r.currency == "USD" else fmt.naira(s.stake)
        rows.append([InlineKeyboardButton(f"{fmt.NUMS[i] if i < len(fmt.NUMS) else '▸'} {r.book}: {money} on {r.label()}"[:60],
                                          url=r.url)])
    return InlineKeyboardMarkup(rows) if rows else None


BACK_LIST = InlineKeyboardButton("⬅️ Back to list", callback_data="back:0")


def with_back(markup, *extra) -> InlineKeyboardMarkup:
    rows = [list(r) for r in markup.inline_keyboard] if markup else []
    return InlineKeyboardMarkup(rows + [list(extra) or [BACK_LIST]])


async def tidy_delete(bot, chat_id, message_id):
    """Best effort: remove an old bot (or command) message so the chat stays clean."""
    if not message_id:
        return
    try:
        await bot.delete_message(chat_id=chat_id, message_id=message_id)
    except Exception:  # noqa: BLE001 - too old, already gone, or fake bot in tests
        pass


async def edit_or_send(bot, chat_id, message_id, text, markup=None):
    """Edit the message in place; if Telegram refuses (too old / deleted), send a new one."""
    if message_id:
        try:
            await bot.edit_message_text(text, chat_id=chat_id, message_id=message_id, parse_mode=ParseMode.HTML,
                                        disable_web_page_preview=True, reply_markup=markup)
            return message_id
        except Exception as e:  # noqa: BLE001
            if "not modified" in str(e).lower():
                return message_id
    msg = await bot.send_message(chat_id, text, parse_mode=ParseMode.HTML, disable_web_page_preview=True,
                                 reply_markup=markup)
    return getattr(msg, "message_id", None)


def review_row(state, deal) -> list:
    st = plays.status(state, deal)
    if st == "published":
        return [InlineKeyboardButton("✅ Published to members", callback_data="noop:0")]
    if st == "skipped":
        return [InlineKeyboardButton("📣 Publish anyway", callback_data=f"pub:{deal.num}")]
    return [InlineKeyboardButton("📣 Publish to members", callback_data=f"pub:{deal.num}"),
            InlineKeyboardButton("⏭ Skip", callback_data=f"skip:{deal.num}")]


def deal_view(state, scanner, deal):
    rate, live = scanner.fx
    base = kb(deal, float(state["bank"]))
    rows = [list(r) for r in base.inline_keyboard] if base else []
    if deal.kind in plays.SPORT_KINDS:
        rows.append(review_row(state, deal))
    return fmt.deal_text(deal, float(state["bank"]), rate, live), with_back(InlineKeyboardMarkup(rows) if rows else None)


async def send_deal(bot, state, scanner, deal, chat_id=None, message_id=None):
    text, markup = deal_view(state, scanner, deal)
    return await edit_or_send(bot, chat_id or state.owner, message_id, text, markup)


async def run_and_alert(bot, state, scanner, announce_chat=None, progress=None) -> dict:
    """Full scan + alerts for new/improved deals. Used by /scan (with a live loading message in
    `announce_chat`) and by POST /scan from cron (no loading message, only results)."""
    live = None
    prog = progress
    asked_relay = False
    if announce_chat is not None and gh.enabled() and scanner.relay.stale(scanner.relay_needed() or ()):
        asked_relay = await gh.dispatch()   # never from POST /scan (the workflow itself calls that)
    if announce_chat is not None:
        await tidy_delete(bot, announce_chat, state.data.get("scan_msg"))
        prog = Progress(f"{config.BRAND.upper()} · Scanning books", scanner.source_names(state))
        msg = await bot.send_message(announce_chat, prog.text(), parse_mode=ParseMode.HTML)
        state["scan_msg"] = getattr(msg, "message_id", None)
        live = LiveMessage(bot, announce_chat, msg.message_id, prog.text)
        prog.on_change = live.poke
    try:
        summary = await scanner.scan(state, progress=prog)
    except Exception as e:  # noqa: BLE001
        if live:
            await live.finish(f"⛔ <b>Scan failed</b> · {esc(type(e).__name__)}\n<i>/books shows source status.</i>")
        raise
    fresh = [d for d in scanner.deals
             if d.margin >= (float(state["min"]) if d.kind in ("sport", "boost") else d.margin)
             and should_alert(state["sent"], d.key, d.margin)]
    sent = 0
    import adminops
    if fresh and adminops.alerts_on(state):
        try:
            n = len(fresh)
            await send_deal_list(bot, state, scanner, fresh, state.owner,
                                 title=f"🔔 {n} new deal{'s' if n != 1 else ''} to review")
            for d in fresh:
                mark_sent(state["sent"], d.key, d.margin)
            sent = n
        except Exception as e:  # noqa: BLE001
            log.warning("send failed: %s", type(e).__name__)
    summary["alerts_sent"] = sent
    if live:
        text = summary_text(scanner, prog, summary)
        if asked_relay:
            text += ("\n<i>🔁 Asked GitHub for fresh relay data; it lands in ~3 min and the follow-up scan "
                     "alerts anything new.</i>")
        if not sent:
            text += ("\n\n😴 <b>Nothing new since my last list.</b> "
                     + ("<i>/deals shows the current ones.</i>" if scanner.deals else
                        "<i>No arbs right now. Next auto-scan within 6 h.</i>"))
        await live.finish(text)
    await state.save()
    return summary


def summary_text(scanner, prog, summary) -> str:
    ok, bad = prog.summary_counts()
    kinds = {}
    for d in scanner.deals:
        kinds[d.kind] = kinds.get(d.kind, 0) + 1
    names = {"sport": "sure-bet deals", "boost": "boost deals"}
    icons = {"sport": "🎯", "boost": "🚀"}
    found = " · ".join(f"{icons[k]} {n} {names[k]}" for k, n in kinds.items() if k in names) or "none"
    best = max(scanner.deals, key=lambda d: d.margin, default=None)
    lines = [f"<b>✅ Scan done</b> · {summary['seconds']:.0f}s",
             f"Checked {summary['events']} matches/markets",
             f"Found: {found}"]
    if best is not None:
        lines.append(f"Best: <b>#{best.num} {best.margin:+.2f}% profit</b> · {esc(best.title)}")
    lines += ["", f"Sites checked ✅ {len(ok)}" + (f" · couldn't reach ⚠️ {len(bad)}" if bad else "")]
    if bad:
        lines.append(f"<i>Couldn't reach: {esc(', '.join(bad))}</i>")
    relay = (summary or {}).get("relay") or getattr(scanner, "relay_used", {}) or {}
    for name, via in relay.items():
        lines.append(f"📡 {esc(name)} · {esc(via)}")
    return "\n".join(lines)


async def start(update: Update, ctx):
    state, scanner = ctx_objs(ctx)
    chat = update.effective_chat
    if state.owner is None and chat.type == "private":
        await state.claim(chat.id)
        note = (f"🔐 You're the owner now (chat id <code>{chat.id}</code>). "
                f"For extra safety set <code>OWNER_CHAT_ID={chat.id}</code> on Render.")
        await update.effective_message.reply_text(welcome_text(state, scanner, note), reply_markup=welcome_kb(),
                                                  **HTML)
        return
    if state.owner is not None and chat.id != state.owner:
        await subs.on_start(update, ctx, state, scanner)
        return
    if not await guard(update, ctx):
        return
    await owner_menu(ctx.bot, state)
    await update.effective_message.reply_text(welcome_text(state, scanner), reply_markup=welcome_kb(), **HTML)


def is_owner(update, state) -> bool:
    chat = update.effective_chat
    return bool(chat and state.owner is not None and chat.id == state.owner)


async def help_cmd(update, ctx):
    state, scanner = ctx_objs(ctx)
    if state.owner is not None and not is_owner(update, state):
        await subs.on_start(update, ctx, state, scanner)
        return
    if await guard(update, ctx):
        await update.effective_message.reply_text(HELP, **HTML)


async def scan_cmd(update, ctx):
    if not await guard(update, ctx):
        return
    state, scanner = ctx_objs(ctx)
    if scanner.lock.locked():
        await update.effective_message.reply_text("⏳ A scan is already running.")
        return
    await tidy_delete(ctx.bot, update.effective_chat.id, update.effective_message.message_id)
    await run_and_alert(ctx.bot, state, scanner, announce_chat=update.effective_chat.id)


async def deals_cmd(update, ctx):
    state, scanner = ctx_objs(ctx)
    if state.owner is not None and not is_owner(update, state):
        await subs.on_deals(update, ctx, state, scanner)
        return
    if not await guard(update, ctx):
        return
    await send_deals(ctx.bot, state, scanner, update.effective_chat.id)
    await tidy_delete(ctx.bot, update.effective_chat.id, update.effective_message.message_id)


def deals_kb(deals) -> InlineKeyboardMarkup:
    btns = [InlineKeyboardButton(fmt.KEYCAPS[i] if i < len(fmt.KEYCAPS) else str(i + 1), callback_data=f"det:{d.num}")
            for i, d in enumerate(deals)]
    rows = [btns[i:i + 5] for i in range(0, len(btns), 5)]
    return InlineKeyboardMarkup(rows + ([app_button("📱 Open in app")] if app_url() else []))


def list_view(state, scanner, deals, title=""):
    deals = fmt.by_start(deals)[:10]
    rate, _ = scanner.fx
    text = fmt.deals_list(deals, float(state["bank"]), rate, title)
    if len(scanner.deals) > 10 and not title:
        text += f"\n<i>…and {len(scanner.deals) - 10} more (showing the soonest 10).</i>"
    return text, deals_kb(deals)


async def send_deal_list(bot, state, scanner, deals, chat_id, title=""):
    """Only one deal list lives in the chat: the old one is deleted when a new one is sent."""
    text, markup = list_view(state, scanner, deals, title)
    await tidy_delete(bot, chat_id, state.data.get("list_msg"))
    msg = await bot.send_message(chat_id, text, parse_mode=ParseMode.HTML, disable_web_page_preview=True,
                                 reply_markup=markup)
    state["list_msg"] = getattr(msg, "message_id", None)


async def send_deals(bot, state, scanner, chat_id):
    if not scanner.deals:
        await bot.send_message(chat_id, "📊 <b>No open opportunities</b> from the last scan.\n<i>/scan to check now.</i>",
                               **HTML)
        return
    await send_deal_list(bot, state, scanner, scanner.deals, chat_id)
    await state.save()


def _num(s):
    try:
        return float(s.replace(",", "").replace("₦", "").replace("$", ""))
    except (ValueError, AttributeError):
        return None


async def stake_cmd(update, ctx):
    if not await guard(update, ctx):
        return
    state, scanner = ctx_objs(ctx)
    args = ctx.args or []
    amt = _num(args[0]) if args else None
    if not amt or amt <= 0:
        await update.effective_message.reply_text("🧮 Usage: /stake <code>50000 [#]</code>", **HTML)
        return
    sport = [d for d in scanner.deals if d.kind in ("sport", "boost")]
    deal = None
    if len(args) > 1:
        n = _num(args[1])
        deal = next((d for d in scanner.deals if d.num == n), None)
        if deal and deal.kind not in ("sport", "boost"):
            await update.effective_message.reply_text("ℹ️ Splits are for sports deals only.")
            return
    elif sport:
        deal = sport[0]
    if not deal:
        await update.effective_message.reply_text("ℹ️ No such deal. /deals lists them.")
        return
    await update.effective_message.reply_text(split_text(deal, amt, scanner), reply_markup=bet_links_kb(deal, amt, scanner), **HTML)


def split_text(deal, amt, scanner) -> str:
    rate, live = scanner.fx
    return fmt.split_text(deal, amt, rate, live)


async def _set_num(update, ctx, key, label, lo, hi, fmt_fn):
    if not await guard(update, ctx):
        return
    state, _ = ctx_objs(ctx)
    v = _num(ctx.args[0]) if ctx.args else None
    if v is None or not (lo <= v <= hi):
        await update.effective_message.reply_text(
            f"{label}: <code>{esc(fmt_fn(state[key]))}</code>\n<i>Change: /{key} {lo:g}–{hi:g}</i>", **HTML)
        return
    state[key] = v
    await state.save()
    await update.effective_message.reply_text(f"✅ {label} set to <code>{esc(fmt_fn(v))}</code>", **HTML)


async def bank_cmd(update, ctx):
    state, scanner = ctx_objs(ctx)
    if state.owner is not None and not is_owner(update, state):
        await subs.on_bank(update, ctx, state, scanner, ctx.args)
        return
    await _set_num(update, ctx, "bank", "Bankroll", 100, 100_000_000, fmt.naira)


async def min_cmd(update, ctx):
    await _set_num(update, ctx, "min", "Minimum margin", 0, 50, lambda v: f"{float(v):g}%")


SPORTS_ONLY = "ℹ️ This bot is sportsbooks only now. /deals shows the open sports deals."


async def retired_cmd(update, ctx):
    """/crypto, /nft and /cbank were removed (sportsbooks only). Old menus may still send them."""
    if update.effective_message:
        await update.effective_message.reply_text(SPORTS_ONLY)


async def books_cmd(update, ctx):
    if not await guard(update, ctx):
        return
    state, scanner = ctx_objs(ctx)
    await update.effective_message.reply_text(books_text(state, scanner), **HTML)


def books_text(state, scanner) -> str:
    """Status board: ✅ working · ⚠️ no data/unavailable · ⛔ blocked/failing · ▫️ not tried, with counts."""
    rows, tally = [], {"✅": 0, "⚠️": 0, "⛔": 0, "▫️": 0}

    def row(name, ok, status):
        icon = fmt.status_icon(ok, status)
        tally[icon] += 1
        return f"{icon} <b>{esc(name)}</b> · {esc(status)}"

    rows.append("<b>⚽ Sportsbooks</b>")
    rows += [row(b.name, b.ok, b.status) for b in scanner.books]
    ls = scanner.last_scan
    counts = " · ".join(f"{i} {n}" for i, n in tally.items() if n)
    head = ["<b>📚 Sources</b>", counts or "▫️ nothing tried yet", ""]
    foot = ["", f"🕒 Last scan: {last_scan_when(ls)}",
            (f"<i>{ls['events']} events · {ls['deals']} deals · {ls['sport_requests']} sports requests</i>"
             if ls else "<i>/scan to run the first one.</i>"),
            f"💰 Bank <code>{fmt.naira(float(state['bank']))}</code> · min <code>{float(state['min']):g}%</code>"]
    return "\n".join(head + rows + foot)


async def admin_show(bot, chat_id, message_id, text, markup):
    await edit_or_send(bot, chat_id, message_id, text, markup)


async def on_button(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if (update.callback_query.data or "").startswith("a:"):
        st, sc = ctx_objs(ctx)

        async def show(chat_id, mid, text, markup):
            await admin_show(ctx.bot, chat_id, mid, text, markup)

        async def scan(chat_id):
            await run_and_alert(ctx.bot, st, sc, announce_chat=chat_id)
        await admin.on_button(update, ctx, st, sc, show, scan)
        return
    if (update.callback_query.data or "").startswith("s:"):
        st, sc = ctx_objs(ctx)
        await subs.on_button(update, ctx, st, sc)
        return
    if not await guard(update, ctx):
        return
    q = update.callback_query
    state, scanner = ctx_objs(ctx)
    kind, _, n = (q.data or "").partition(":")
    if kind == "noop":
        await q.answer()
        return
    if kind == "go":
        await on_quick(q, ctx, state, scanner, n)
        return
    if kind == "back":
        await q.answer()
        if not scanner.deals:
            await edit_or_send(ctx.bot, q.message.chat_id, q.message.message_id,
                               "📊 <b>No open opportunities</b> right now.\n<i>/scan to check now.</i>")
            return
        text, markup = list_view(state, scanner, scanner.deals)
        state["list_msg"] = await edit_or_send(ctx.bot, q.message.chat_id, q.message.message_id, text, markup)
        return
    deal = next((d for d in scanner.deals if str(d.num) == n), None)
    if not deal:
        await q.answer("That deal expired (the bot restarted or rescanned). /deals for current ones.", show_alert=True)
        return
    if kind in ("det", "deal"):
        await q.answer()
        await send_deal(ctx.bot, state, scanner, deal, q.message.chat_id, q.message.message_id)
        return
    if kind in ("pub", "skip"):
        import adminops

        async def hook(d):
            return await subs.on_published(ctx.bot, state, scanner, d)
        try:
            _, n = await adminops.review(state, scanner, deal.num, "publish" if kind == "pub" else "skip",
                                         publish_hook=hook, src="bot")
        except (ValueError, LookupError) as e:
            await q.answer(str(e)[:190], show_alert=True)
            return
        if kind == "pub":
            n = n or 0
            await q.answer(f"Published · sent to {n} member{'s' if n != 1 else ''}")
        else:
            await q.answer("Skipped")
        await send_deal(ctx.bot, state, scanner, deal, q.message.chat_id, q.message.message_id)
        return
    if kind == "split":
        await q.answer()
        amt = float(state["bank"])
        markup = with_back(bet_links_kb(deal, amt, scanner),
                           InlineKeyboardButton("⬅️ Back to deal", callback_data=f"deal:{deal.num}"), BACK_LIST)
        await edit_or_send(ctx.bot, q.message.chat_id, q.message.message_id, split_text(deal, amt, scanner), markup)
    elif kind == "ref":
        await q.answer("Re-checking odds…")
        books = sorted({lg.rec.book for lg in deal.legs})
        prog = Progress(f"{config.BRAND.upper()} · Re-checking #{deal.num}", ["FX rate"] + books)
        live = LiveMessage(ctx.bot, q.message.chat_id, q.message.message_id, prog.text)
        await live._edit(prog.text(), reply_markup=None)
        prog.on_change = live.poke
        new = await scanner.refresh(deal, progress=prog)
        if not new or new.margin <= 0:
            live.stop()
            await edit_or_send(ctx.bot, q.message.chat_id, q.message.message_id,
                               f"💨 <b>#{deal.num} is gone</b> · {esc(deal.title)}\n"
                               + (f"<i>Now {new.margin:+.2f}% (was {deal.margin:+.2f}%).</i>" if new
                                  else "<i>Prices no longer available.</i>"),
                               InlineKeyboardMarkup([[BACK_LIST]]))
            return
        live.stop()
        scanner.deals = [new if d.num == deal.num else d for d in scanner.deals]
        text, markup = deal_view(state, scanner, new)
        text = (f"🔄 <i>Odds re-checked just now · {new.margin:+.2f}% (was {deal.margin:+.2f}%)</i>\n\n" + text)
        await edit_or_send(ctx.bot, q.message.chat_id, q.message.message_id, text, markup)


async def on_quick(q, ctx, state, scanner, what):
    """Welcome-card buttons: same as the matching command."""
    chat_id = q.message.chat_id
    if what == "scan":
        if scanner.lock.locked():
            await q.answer("A scan is already running.")
            return
        await q.answer("Scanning…")
        await run_and_alert(ctx.bot, state, scanner, announce_chat=chat_id)
    elif what == "deals":
        await q.answer()
        await send_deals(ctx.bot, state, scanner, chat_id)
    elif what == "bank":
        await q.answer()
        ctx.application.bot_data["await_bank"] = (chat_id, q.message.message_id)
        await edit_or_send(ctx.bot, chat_id, q.message.message_id, bank_prompt(state), bank_kb())
    elif what == "home":
        await q.answer()
        ctx.application.bot_data.pop("await_bank", None)
        await edit_or_send(ctx.bot, chat_id, q.message.message_id, welcome_text(state, scanner), welcome_kb())
    elif what.startswith("bank="):
        await q.answer()
        await apply_bank(ctx, state, scanner, chat_id, q.message.message_id, float(what[5:]))
    elif what == "books":
        await q.answer()
        await ctx.bot.send_message(chat_id, books_text(state, scanner), **HTML)
    else:
        await q.answer()


BANK_PRESETS = (5_000, 10_000, 20_000, 50_000, 100_000)


def bank_prompt(state, err: str = "") -> str:
    return (f"💰 <b>Your bank</b> is <code>{fmt.naira(float(state['bank']))}</code>\n\n"
            "Tap an amount, or just <b>type</b> the new amount in naira (e.g. <code>15000</code>)."
            + (f"\n\n⚠️ {err}" if err else ""))


def bank_kb() -> InlineKeyboardMarkup:
    btns = [InlineKeyboardButton(f"₦{v // 1000:g}k", callback_data=f"go:bank={v}") for v in BANK_PRESETS]
    return InlineKeyboardMarkup([btns[:3], btns[3:], [InlineKeyboardButton("❌ Cancel", callback_data="go:home")]])


async def apply_bank(ctx, state, scanner, chat_id, message_id, v: float):
    ctx.application.bot_data.pop("await_bank", None)
    state["bank"] = v
    await state.save()
    await edit_or_send(ctx.bot, chat_id, message_id,
                       f"✅ <b>Bank set to {fmt.naira(v)}</b>\n<i>Every deal is now worked out for this amount.</i>\n\n"
                       + welcome_text(state, scanner), welcome_kb())


async def on_text(update: Update, ctx):
    """Typed amount after tapping 💰 Set bank. Anything else is ignored."""
    st, sc = ctx_objs(ctx)
    if st.owner is not None and not is_owner(update, st):
        await subs.on_text(update, ctx, st, sc)
        return
    if is_owner(update, st):
        async def show(chat_id, mid, text, markup):
            await admin_show(ctx.bot, chat_id, mid, text, markup)
        if await admin.on_text(update, ctx, st, sc, show):
            return
    pending = ctx.application.bot_data.get("await_bank")
    if not pending or not await guard(update, ctx):
        return
    state, scanner = ctx_objs(ctx)
    chat_id, prompt_id = pending
    if update.effective_chat.id != chat_id:
        return
    raw = (update.effective_message.text or "").lower().replace("₦", "").replace(",", "").replace("naira", "").strip()
    mult = 1000 if raw.endswith("k") else 1
    v = _num(raw.rstrip("k").strip())
    await tidy_delete(ctx.bot, chat_id, update.effective_message.message_id)
    if v is None or not (100 <= v * mult <= 100_000_000):
        await edit_or_send(ctx.bot, chat_id, prompt_id, bank_prompt(state, "That doesn't look like an amount. Try e.g. 15000."),
                           bank_kb())
        return
    await apply_bank(ctx, state, scanner, chat_id, prompt_id, v * mult)


async def subs_cmd(update, ctx):
    if not await guard(update, ctx):
        return
    state, _ = ctx_objs(ctx)
    await update.effective_message.reply_text(subs.subs_text(state), **HTML)


async def payinfo_cmd(update, ctx):
    """/payinfo 0x<40 hex>: the USDT (BEP20) address members pay to."""
    if not await guard(update, ctx):
        return
    state, _ = ctx_objs(ctx)
    text = (update.effective_message.text or "").partition(" ")[2].strip()
    if not text:
        cur = pay.address(state)
        await update.effective_message.reply_text(
            "Send <code>/payinfo 0xYourUSDTaddress</code> (BEP20 / BNB Smart Chain, 0x + 40 hex characters). "
            "Members pay USDT there."
            + (f"\n\nNow: <code>{cur}</code>" if cur else "\n\nNot set yet."), **HTML)
        return
    a = pay.valid_address(text)
    if not a:
        await update.effective_message.reply_text(
            "That isn't a valid BEP20 address. It must start with 0x followed by 40 hex characters.", **HTML)
        return
    state["pay_addr"] = a
    await state.save()
    await update.effective_message.reply_text(f"Payment address saved:\n<code>{a}</code>\nMembers now pay USDT "
                                              "(BEP20) to it; payments are matched automatically.", **HTML)


async def price_cmd(update, ctx):
    """/price 2weeks|monthly <stars>   (/price usdt 2weeks 6.99 for the hidden USDT checkout)"""
    if not await guard(update, ctx):
        return
    state, _ = ctx_objs(ctx)
    a = [x.lower() for x in (ctx.args or [])]
    try:
        if a[:1] == ["usdt"]:
            if len(a) != 3:
                raise ValueError("use /price usdt 2weeks 6.99")
            pay.set_price(state, a[1], float(a[2]))
        else:
            if len(a) != 2:
                raise ValueError("use /price 2weeks 540 or /price monthly 2160 (Stars)")
            __import__("adminops").set_price(state, a[0], a[1], src="bot")
    except ValueError as e:
        await update.effective_message.reply_text(f"{esc(str(e))}\n\n" + plans_text(state), **HTML)
        return
    await state.save()
    await update.effective_message.reply_text("Saved.\n\n" + plans_text(state), **HTML)


async def promo_cmd(update, ctx):
    """/promo monthly 1000 | /promo monthly off | /promo off   (prefix usdt for the USDT prices)"""
    if not await guard(update, ctx):
        return
    state, _ = ctx_objs(ctx)
    a = [x.lower() for x in (ctx.args or [])]
    mod = stars
    if a[:1] == ["usdt"]:
        mod, a = pay, a[1:]
    conv = (lambda v: float(v)) if mod is pay else (lambda v: v)
    import adminops
    try:
        if a == ["off"] and mod is stars:
            adminops.promo_off(state, src="bot")
        elif a == ["off"]:
            for k in mod.PLAN_ORDER:
                mod.set_promo(state, k, None)
        elif len(a) == 2 and mod is stars:
            adminops.set_promo(state, a[0], None if a[1] == "off" else a[1], src="bot")
        elif len(a) == 2 and a[1] == "off":
            mod.set_promo(state, a[0], None)
        elif len(a) == 2:
            mod.set_promo(state, a[0], conv(a[1]))
        else:
            raise ValueError("use /promo monthly 1000, /promo monthly off or /promo off")
    except ValueError as e:
        await update.effective_message.reply_text(f"{esc(str(e))}\n\n" + plans_text(state), **HTML)
        return
    await state.save()
    await update.effective_message.reply_text("Saved.\n\n" + plans_text(state), **HTML)


async def loyalty_cmd(update, ctx):
    """/loyalty 75 (Stars off) | on | off   (/loyalty usdt 1 for the USDT checkout)"""
    if not await guard(update, ctx):
        return
    state, _ = ctx_objs(ctx)
    a = [x.lower() for x in (ctx.args or [])]
    ly = pay.loyalty(state)
    try:
        if a and a[0] in ("on", "off"):
            ly["on"] = a[0] == "on"
        elif a[:1] == ["usdt"] and len(a) == 2:
            v = _num(a[1])
            if v is None or not 0 <= v <= 100:
                raise ValueError("use /loyalty usdt 1")
            ly.update(off=v)
        elif a:
            __import__("adminops").set_loyalty(state, a[0], src="bot")
            ly = pay.loyalty(state)
    except ValueError as e:
        await update.effective_message.reply_text(f"{esc(str(e))}. Use /loyalty 75, /loyalty on or /loyalty off.")
        return
    state.data["loyalty"] = ly
    await state.save()
    await update.effective_message.reply_text(plans_text(state), **HTML)


async def refund_cmd(update, ctx):
    """/refund <telegram_payment_charge_id>: refundStarPayment, then the plan's days are removed."""
    if not await guard(update, ctx):
        return
    state, _ = ctx_objs(ctx)
    a = ctx.args or []
    if len(a) != 1:
        rows = [f"• <code>{esc(k)}</code> · {stars.stars(v['amount'])} · {esc(v['plan'])} · {esc(v['chat'])}"
                + (" · refunded" if v.get("refunded_at") else "") for k, v in stars.recent(state)]
        await update.effective_message.reply_text("Use <code>/refund charge_id</code>.\n\n<b>Recent Stars payments</b>\n"
                                                  + ("\n".join(rows) or "None yet."), **HTML)
        return
    import adminops
    try:
        e = await adminops.refund(ctx.bot, state, a[0], src="bot")
    except Exception as ex:  # noqa: BLE001
        await update.effective_message.reply_text(f"Not refunded: {esc(str(ex)[:200])}.", **HTML)
        return
    s = subs.rec(state, e["chat"])
    await update.effective_message.reply_text(
        f"Refunded {stars.stars(e['amount'])} to {subs.who(s, e['chat'])}. {e['days']} days removed; access now "
        + (f"until {subs.until_text(float(s['until']))}." if float(s.get("until") or 0) > time.time() else "ended."),
        **HTML)


async def usdt_cmd(update, ctx):
    if not await guard(update, ctx):
        return
    state, _ = ctx_objs(ctx)
    a = [x.lower() for x in (ctx.args or [])]
    if a and a[0] in ("on", "off"):
        import adminops
        adminops.set_usdt(state, a[0] == "on", src="bot")
        await state.save()
    on = stars.usdt_on(state)
    await update.effective_message.reply_text(
        f"USDT checkout for members: <b>{'on' if on else 'off'}</b>. "
        + ("Members see the USDT (BEP20) plans instead of Stars." if on else "Members pay with Telegram Stars only.")
        + "\n<i>/usdt on · /usdt off</i>", **HTML)


async def terms_cmd(update, ctx):
    state, scanner = ctx_objs(ctx)
    chat_id = update.effective_chat.id
    text, markup = subs.terms_view(state, chat_id)
    await update.effective_message.reply_text(text, reply_markup=markup, **HTML)


async def paysupport_cmd(update, ctx):
    state, _ = ctx_objs(ctx)
    chat_id = update.effective_chat.id
    msg = (update.effective_message.text or "").partition(" ")[2].strip()
    if msg:
        await subs.forward_support(ctx.bot, state, update.effective_user, chat_id, msg)
        return
    ctx.application.bot_data.setdefault("await_support", set()).add(chat_id)
    await update.effective_message.reply_text(stars.support_text(esc(config.BRAND))
                                              + "\n\n<i>Or just type your message now.</i>", **HTML)


async def precheckout(update, ctx):
    state, _ = ctx_objs(ctx)
    await subs.on_precheckout(update, ctx, state)


async def successful_payment(update, ctx):
    state, _ = ctx_objs(ctx)
    await subs.on_successful_payment(update, ctx, state)


def plans_text(state) -> str:
    ly = pay.loyalty(state)
    t = ("<b>Plans (Telegram Stars)</b>\n" + "\n".join(f"• {stars.plan_label(state, k)}" for k in stars.PLAN_ORDER)
         + "\nLoyalty: " + (f"{stars.stars(stars.loyalty_off(state))} off after {ly['after']} paid periods in a row"
                            if ly["on"] else "off"))
    if stars.usdt_on(state):
        t += ("\n\n<b>USDT checkout (on)</b>\n" + "\n".join(f"• {pay.plan_label(state, k)}" for k in pay.PLAN_ORDER)
              + f"\nLoyalty: {pay.usdt(ly['off'])} USDT")
    return t


async def assign_cmd(update, ctx):
    if not await guard(update, ctx):
        return
    state, _ = ctx_objs(ctx)
    a = ctx.args or []
    if len(a) < 2 or not a[1].lstrip("-").isdigit():
        unm = pay.p(state)["unm"]
        await update.effective_message.reply_text(
            "Use <code>/assign payment_id user_id [2weeks|monthly]</code>.\n"
            + ("\n".join(f"• <code>{k}</code> · {v['amount']} USDT" for k, v in unm.items()) or "No unmatched payments."),
            **HTML)
        return
    try:
        until = await subs.assign(ctx.bot, state, a[0], int(a[1]), a[2].lower() if len(a) > 2 else None)
    except ValueError as e:
        await update.effective_message.reply_text(f"Not assigned: {esc(str(e))}.")
        return
    await update.effective_message.reply_text(f"Assigned. Access until {subs.until_text(until)}.")


async def admin_cmd(update, ctx):
    if not await guard(update, ctx):
        return
    state, scanner = ctx_objs(ctx)
    text, markup = admin.home_view(state, scanner)
    await update.effective_message.reply_text(text, reply_markup=markup, **HTML)


async def stats_cmd(update, ctx):
    state, scanner = ctx_objs(ctx)
    if is_owner(update, state):
        text, markup = admin.stats_view(state)
        await update.effective_message.reply_text(text, reply_markup=markup, **HTML)
        return
    import members
    if not subs.active(state, update.effective_chat.id) and not subs.rec(state, update.effective_chat.id).get("placed"):
        return await subs.on_start(update, ctx, state, scanner)
    await update.effective_message.reply_text(members.stats_text(state, update.effective_chat.id), **HTML)


async def grant_cmd(update, ctx):
    if not await guard(update, ctx):
        return
    state, _ = ctx_objs(ctx)
    a = ctx.args or []
    if not a or not a[0].lstrip("-").isdigit():
        await update.effective_message.reply_text("Use <code>/grant chat_id [days]</code>. /subs lists ids.", **HTML)
        return
    days = _num(a[1]) if len(a) > 1 else subs.PERIOD_DAYS
    days = days if days and 0 < days <= 366 else subs.PERIOD_DAYS
    import adminops
    until = await adminops.grant(None, state, int(a[0]), days, src="bot", notify=False)
    await update.effective_message.reply_text(f"Access for <code>{a[0]}</code> until {subs.until_text(until)}.", **HTML)
    try:
        await ctx.bot.send_message(int(a[0]), f"<b>You're in.</b> Access until <b>{subs.until_text(until)}</b>. "
                                              "Tap /deals anytime; new deals arrive here automatically.", **HTML)
    except Exception as e:  # noqa: BLE001
        log.warning("grant notify failed: %s", type(e).__name__)


async def revoke_cmd(update, ctx):
    if not await guard(update, ctx):
        return
    state, _ = ctx_objs(ctx)
    a = ctx.args or []
    import adminops
    try:
        adminops.revoke(state, a[0] if a else "", src="bot")
    except ValueError:
        await update.effective_message.reply_text("Use <code>/revoke chat_id</code>. /subs lists ids.", **HTML)
        return
    await state.save()
    await update.effective_message.reply_text(f"Access removed for <code>{esc(a[0])}</code>.", **HTML)


SUB_COMMANDS = [("start", "Your access and today's deals"), ("deals", "Open deals"),
                ("bank", "Set your bank: /bank 20000"),
                ("stats", "Your results: staked, profit, ROI"),
                ("ref", "Refer & earn: your link and balance"),
                ("withdraw", "Withdraw your referral balance"),
                ("terms", "Terms of membership"),
                ("paysupport", "Help with a payment or a refund")]


async def ref_cmd(update, ctx):
    state, scanner = ctx_objs(ctx)
    await subs.on_ref(update, ctx, state, scanner)


async def withdraw_cmd(update, ctx):
    state, scanner = ctx_objs(ctx)
    await subs.on_withdraw(update, ctx, state, scanner)


async def payout_cmd(update, ctx):
    """Owner marks a referral payout as sent (paid by hand; the bot never moves money)."""
    if not await guard(update, ctx):
        return
    state, _ = ctx_objs(ctx)
    a = ctx.args or []
    if not a or not a[0].lstrip("-").isdigit():
        await update.effective_message.reply_text(
            "Use <code>/payout chat_id [amount]</code> after you've sent the money. "
            "No amount = the full balance. /subs lists balances owed.", **HTML)
        return
    amt = _num(a[1]) if len(a) > 1 else None
    if len(a) > 1 and (amt is None or amt <= 0):
        await update.effective_message.reply_text("That amount doesn't look right. Try e.g. <code>/payout 12345 1000</code>.",
                                                  **HTML)
        return
    try:
        paid, bal = refs.payout(state, int(a[0]), amt)
    except ValueError as e:
        await update.effective_message.reply_text(f"Not recorded: {esc(str(e))}.", **HTML)
        return
    await state.save()
    await update.effective_message.reply_text(
        f"Payout of <b>{fmt.naira(paid)}</b> recorded for <code>{esc(a[0])}</code>. Balance left: {fmt.naira(bal)}.", **HTML)
    try:
        await ctx.bot.send_message(int(a[0]), f"<b>Referral payout sent.</b> {fmt.naira(paid)} was paid to you. "
                                              f"Balance now <b>{fmt.naira(bal)}</b>.", **HTML)
    except Exception as e:  # noqa: BLE001
        log.warning("payout notify failed: %s", type(e).__name__)


async def owner_menu(bot, state):
    """The app and the full command list only show in the owner's chat."""
    if state.owner is None:
        return
    try:
        await bot.set_my_commands([BotCommand(c, d) for c, d in COMMANDS], scope=BotCommandScopeChat(state.owner))
        if app_url():
            await bot.set_chat_menu_button(chat_id=state.owner,
                                           menu_button=MenuButtonWebApp("📱 App", WebAppInfo(url=app_url())))
    except Exception as e:  # noqa: BLE001
        log.warning("owner menu failed: %s", type(e).__name__)


def register(app: Application):
    for name, fn in (("start", start), ("help", help_cmd), ("scan", scan_cmd), ("deals", deals_cmd),
                     ("stake", stake_cmd), ("bank", bank_cmd), ("min", min_cmd),
                     ("cbank", retired_cmd), ("crypto", retired_cmd), ("nft", retired_cmd), ("books", books_cmd),
                     ("subs", subs_cmd), ("payinfo", payinfo_cmd), ("grant", grant_cmd), ("revoke", revoke_cmd),
                     ("payout", payout_cmd), ("ref", ref_cmd), ("withdraw", withdraw_cmd), ("price", price_cmd),
                     ("promo", promo_cmd), ("loyalty", loyalty_cmd), ("assign", assign_cmd), ("admin", admin_cmd),
                     ("stats", stats_cmd), ("refund", refund_cmd), ("usdt", usdt_cmd), ("terms", terms_cmd),
                     ("paysupport", paysupport_cmd)):
        app.add_handler(CommandHandler(name, fn))
    app.add_handler(PreCheckoutQueryHandler(precheckout))
    app.add_handler(MessageHandler(filters.SUCCESSFUL_PAYMENT, successful_payment))
    app.add_handler(CallbackQueryHandler(on_button))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))


async def post_init(app: Application):
    try:
        await app.bot.set_my_commands([BotCommand(c, d) for c, d in SUB_COMMANDS], scope=BotCommandScopeDefault())
        await app.bot.set_chat_menu_button(menu_button=MenuButtonCommands())
        await owner_menu(app.bot, app.bot_data["state"])
    except Exception as e:  # noqa: BLE001
        log.warning("set commands failed: %s", type(e).__name__)
    if os.environ.get("SET_BOT_PROFILE", "").strip() == "1":
        try:
            await app.bot.set_my_description(description=DESCRIPTION)
            await app.bot.set_my_short_description(short_description=SHORT_DESCRIPTION)
        except Exception as e:  # noqa: BLE001
            log.warning("set description failed: %s", type(e).__name__)
