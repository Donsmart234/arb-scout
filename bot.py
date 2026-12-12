"""Telegram side: owner-only commands, deal alerts with Split/Refresh buttons."""
from __future__ import annotations

import logging
from html import escape as esc

from telegram import BotCommand, InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes

import fmt
from progress import LiveMessage, Progress
from state import mark_sent, should_alert

log = logging.getLogger("bot")

HELP = (
    "<b>Arb Scout</b> — read-only alerts, it never places bets or trades.\n\n"
    "/scan — scan now\n"
    "/deals — latest open opportunities\n"
    "/stake 50000 [deal#] — split an amount across a deal's legs\n"
    "/bank 70000 — default naira bankroll for splits\n"
    "/min 3 — minimum sports margin % to alert\n"
    "/cbank 50 — crypto bankroll in USD\n"
    "/crypto on|off — CEX gaps + naira P2P spread\n"
    "/nft on|off — NFT floor vs bid (Magic Eden)\n"
    "/books — which sources work + last scan status\n"
    "/help — this list\n\n"
    "Scans also run every 6 hours (00/06/12/18 UTC)."
)
COMMANDS = [("scan", "Scan now"), ("deals", "Latest open opportunities"), ("stake", "Split an amount: /stake 50000 [deal#]"),
            ("bank", "Set naira bankroll"), ("min", "Set minimum margin %"), ("cbank", "Set crypto bankroll (USD)"),
            ("crypto", "Crypto gaps on/off"), ("nft", "NFT gaps on/off"), ("books", "Source status"),
            ("help", "Help")]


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
        await update.effective_message.reply_text("Sorry, this is a private bot.")
    return False


def kb(deal, bank) -> InlineKeyboardMarkup | None:
    if deal.kind not in ("sport", "boost"):
        return None
    return InlineKeyboardMarkup([[InlineKeyboardButton(f"Split {fmt.naira(bank)}", callback_data=f"split:{deal.num}"),
                                  InlineKeyboardButton("Refresh odds", callback_data=f"ref:{deal.num}")]])


async def send_deal(bot, state, scanner, deal, chat_id=None):
    rate, live = scanner.fx
    await bot.send_message(chat_id or state.owner, fmt.deal_text(deal, float(state["bank"]), rate, live),
                           parse_mode=ParseMode.HTML, disable_web_page_preview=True,
                           reply_markup=kb(deal, float(state["bank"])))


async def run_and_alert(bot, state, scanner, announce_chat=None) -> dict:
    """Full scan + alerts for new/improved deals. Used by /scan (with a live loading message in
    `announce_chat`) and by POST /scan from cron (no loading message, only results)."""
    live = prog = None
    if announce_chat is not None:
        prog = Progress("🔎 Scanning…", scanner.source_names(state))
        msg = await bot.send_message(announce_chat, prog.text(), parse_mode=ParseMode.HTML)
        live = LiveMessage(bot, announce_chat, msg.message_id, prog.text)
        prog.on_change = live.poke
    try:
        summary = await scanner.scan(state, progress=prog)
    except Exception as e:  # noqa: BLE001
        if live:
            await live.finish(f"Scan failed: {esc(type(e).__name__)}. /books for source status.")
        raise
    if live:
        await live.finish(summary_text(scanner, prog, summary))
    sent = 0
    for d in scanner.deals:
        thr = float(state["min"]) if d.kind in ("sport", "boost") else d.margin
        if d.margin < thr:
            continue
        if should_alert(state["sent"], d.key, d.margin):
            try:
                await send_deal(bot, state, scanner, d)
                mark_sent(state["sent"], d.key, d.margin)
                sent += 1
            except Exception as e:  # noqa: BLE001
                log.warning("send failed: %s", type(e).__name__)
    summary["alerts_sent"] = sent
    await state.save()
    if announce_chat is not None and not sent:
        await bot.send_message(announce_chat, "No new or improved opportunities to alert. "
                               + ("/deals shows the open ones." if scanner.deals else ""))
    return summary


def summary_text(scanner, prog, summary) -> str:
    ok, bad = prog.summary_counts()
    kinds = {}
    for d in scanner.deals:
        kinds[d.kind] = kinds.get(d.kind, 0) + 1
    names = {"sport": "arbs", "boost": "boost arbs", "cex": "CEX gaps", "p2p": "P2P spreads", "nft": "NFT gaps"}
    found = ", ".join(f"{n} {names[k]}" for k, n in kinds.items()) or "none"
    lines = [f"<b>✅ Scan done in {summary['seconds']:.0f}s</b>",
             f"{summary['events']} events compared · opportunities: {found}",
             f"Sources OK ({len(ok)}): {esc(', '.join(ok)) or '-'}"]
    if bad:
        lines.append(f"Blocked / no data ({len(bad)}): {esc(', '.join(bad))}")
    return "\n".join(lines)


async def start(update: Update, ctx):
    state, _ = ctx_objs(ctx)
    chat = update.effective_chat
    if state.owner is None and chat.type == "private":
        await state.claim(chat.id)
        await update.effective_message.reply_text(
            f"You're the owner now (chat id {chat.id}). For extra safety set OWNER_CHAT_ID={chat.id} on Render.\n\n"
            + HELP, parse_mode=ParseMode.HTML)
        return
    if not await guard(update, ctx):
        return
    await update.effective_message.reply_text(HELP, parse_mode=ParseMode.HTML)


async def help_cmd(update, ctx):
    if await guard(update, ctx):
        await update.effective_message.reply_text(HELP, parse_mode=ParseMode.HTML)


async def scan_cmd(update, ctx):
    if not await guard(update, ctx):
        return
    state, scanner = ctx_objs(ctx)
    if scanner.lock.locked():
        await update.effective_message.reply_text("A scan is already running.")
        return
    await run_and_alert(ctx.bot, state, scanner, announce_chat=update.effective_chat.id)


async def deals_cmd(update, ctx):
    if not await guard(update, ctx):
        return
    state, scanner = ctx_objs(ctx)
    if not scanner.deals:
        await update.effective_message.reply_text("No open opportunities from the last scan. /scan to check now.")
        return
    for d in scanner.deals[:10]:
        await send_deal(ctx.bot, state, scanner, d, update.effective_chat.id)
    if len(scanner.deals) > 10:
        await update.effective_message.reply_text(f"…and {len(scanner.deals) - 10} more (showing the best 10).")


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
        await update.effective_message.reply_text("Usage: /stake 50000 [deal#]")
        return
    sport = [d for d in scanner.deals if d.kind in ("sport", "boost")]
    deal = None
    if len(args) > 1:
        n = _num(args[1])
        deal = next((d for d in scanner.deals if d.num == n), None)
        if deal and deal.kind not in ("sport", "boost"):
            await update.effective_message.reply_text("Splits are for sports deals only.")
            return
    elif sport:
        deal = sport[0]
    if not deal:
        await update.effective_message.reply_text("No such deal. /deals to list them.")
        return
    await update.effective_message.reply_text(split_text(deal, amt, scanner), parse_mode=ParseMode.HTML,
                                              disable_web_page_preview=True)


def split_text(deal, amt, scanner) -> str:
    rate, live = scanner.fx
    sp = fmt.sport_split(deal, amt, rate)
    return "\n".join([f"<b>Split #{deal.num} for {fmt.naira(amt)}</b> — {esc(deal.title)}"]
                     + fmt.split_lines(deal, sp, live) + ["", fmt.RISK_SPORT])


async def _set_num(update, ctx, key, label, lo, hi, fmt_fn):
    if not await guard(update, ctx):
        return
    state, _ = ctx_objs(ctx)
    v = _num(ctx.args[0]) if ctx.args else None
    if v is None or not (lo <= v <= hi):
        await update.effective_message.reply_text(f"{label} is {fmt_fn(state[key])}. Change: /{key} <{lo:g}–{hi:g}>")
        return
    state[key] = v
    await state.save()
    await update.effective_message.reply_text(f"{label} set to {fmt_fn(v)}.")


async def bank_cmd(update, ctx):
    await _set_num(update, ctx, "bank", "Bankroll", 100, 100_000_000, fmt.naira)


async def min_cmd(update, ctx):
    await _set_num(update, ctx, "min", "Minimum margin", 0, 50, lambda v: f"{float(v):g}%")


async def cbank_cmd(update, ctx):
    await _set_num(update, ctx, "cbank", "Crypto bankroll", 5, 1_000_000, fmt.usd)


async def _toggle(update, ctx, key, label):
    if not await guard(update, ctx):
        return
    state, _ = ctx_objs(ctx)
    a = (ctx.args[0].lower() if ctx.args else "")
    if a in ("on", "off"):
        state[key] = a == "on"
        await state.save()
    await update.effective_message.reply_text(f"{label}: {'on' if state[key] else 'off'}. (/{key} on|off)")


async def crypto_cmd(update, ctx):
    await _toggle(update, ctx, "crypto", "Crypto scans (CEX gaps + naira P2P)")


async def nft_cmd(update, ctx):
    await _toggle(update, ctx, "nft", "NFT scans")


async def books_cmd(update, ctx):
    if not await guard(update, ctx):
        return
    state, scanner = ctx_objs(ctx)
    ls = scanner.last_scan
    lines = ["<b>Sportsbooks</b>"]
    for b in scanner.books:
        icon = "✅" if b.ok else ("⛔" if b.ok is False else "▫️")
        lines.append(f"{icon} {esc(b.name)}: {esc(b.status)}")
    for title, keys, on in (("Crypto", ("Binance", "Bybit", "OKX", "KuCoin", "Gate", "MEXC", "Bybit P2P",
                                        "Binance P2P", "P2P spread"), state["crypto"]),
                            ("NFT", ("Magic Eden", "OpenSea", "Blur"), state["nft"])):
        lines += ["", f"<b>{title}</b> ({'on' if on else 'off'})"]
        for k in keys:
            st = scanner.other_status.get(k)
            if st:
                lines.append(f"{'✅' if st['ok'] else '⛔'} {esc(k)}: {esc(st['status'])}")
            elif k != "P2P spread":
                lines.append(f"▫️ {esc(k)}: not tried yet")
    lines += ["", f"Last scan: {ls.get('at', 'never')}" + (f" · {ls['events']} events, {ls['deals']} deals, "
                                                            f"{ls['sport_requests']} sports requests" if ls else ""),
              f"Bank {fmt.naira(float(state['bank']))} · min {float(state['min']):g}% · crypto bank "
              f"{fmt.usd(float(state['cbank']))}"]
    await update.effective_message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)


async def on_button(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await guard(update, ctx):
        return
    q = update.callback_query
    state, scanner = ctx_objs(ctx)
    kind, _, n = (q.data or "").partition(":")
    deal = next((d for d in scanner.deals if str(d.num) == n), None)
    if not deal:
        await q.answer("That deal expired (the bot restarted or rescanned). /deals for current ones.", show_alert=True)
        return
    if kind == "split":
        await q.answer()
        await q.message.reply_text(split_text(deal, float(state["bank"]), scanner), parse_mode=ParseMode.HTML,
                                   disable_web_page_preview=True)
    elif kind == "ref":
        await q.answer("Re-checking odds…")
        books = sorted({lg.rec.book for lg in deal.legs})
        prog = Progress(f"🔄 Refreshing #{deal.num}", ["FX rate"] + books)
        msg = await q.message.reply_text(prog.text(), parse_mode=ParseMode.HTML)
        live = LiveMessage(ctx.bot, msg.chat_id, msg.message_id, prog.text)
        prog.on_change = live.poke
        new = await scanner.refresh(deal, progress=prog)
        if not new or new.margin <= 0:
            await live.finish(f"#{deal.num} {esc(deal.title)}: the arb is gone"
                              + (f" (now {new.margin:+.2f}%)." if new else " (prices no longer available)."))
            return
        await live.finish(f"🔄 #{deal.num} refreshed: now {new.margin:+.2f}% (was {deal.margin:+.2f}%).")
        scanner.deals = [new if d.num == deal.num else d for d in scanner.deals]
        await send_deal(ctx.bot, state, scanner, new, q.message.chat_id)


def register(app: Application):
    for name, fn in (("start", start), ("help", help_cmd), ("scan", scan_cmd), ("deals", deals_cmd),
                     ("stake", stake_cmd), ("bank", bank_cmd), ("min", min_cmd), ("cbank", cbank_cmd),
                     ("crypto", crypto_cmd), ("nft", nft_cmd), ("books", books_cmd)):
        app.add_handler(CommandHandler(name, fn))
    app.add_handler(CallbackQueryHandler(on_button))


async def post_init(app: Application):
    try:
        await app.bot.set_my_commands([BotCommand(c, d) for c, d in COMMANDS])
    except Exception as e:  # noqa: BLE001
        log.warning("set commands failed: %s", type(e).__name__)
