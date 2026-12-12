"""Alert text. Plain, short, HTML parse mode. Never claims guaranteed profit beyond the maths shown."""
from __future__ import annotations

from datetime import datetime
from html import escape as esc
from zoneinfo import ZoneInfo

import config
from arb import SplitLeg, split

TZ = ZoneInfo(config.TZ)
RISK_SPORT = ("⚠️ Odds move. Place the boosted/rarer leg first and confirm the accepted stake before the rest. "
              "Books may limit accounts that arb. Not financial advice.")
RISK_CEX = ("⚠️ Prices move in seconds. Deposits/withdrawals can be suspended or slow, and you need funds already "
            "on both exchanges. Same ticker can be a different token. Read-only alert, not financial advice.")
RISK_P2P = ("⚠️ P2P risk: scams, chargebacks and frozen bank accounts happen. Only release USDT after the naira "
            "is in your account and from the named payer. Prices move. Not financial advice.")
RISK_NFT = ("⚠️ Floors and pool bids change fast and the pool may be drained before you sell. Fees are estimates. "
            "Read-only alert, not financial advice.")


def naira(x: float) -> str:
    return f"₦{x:,.0f}"


def usd(x: float) -> str:
    return f"${x:,.2f}"


def wat(dt: datetime) -> str:
    return dt.astimezone(TZ).strftime("%a %d %b, %H:%M WAT")


def sport_split(deal, amount_ngn: float, fx: float):
    legs = [SplitLeg(odds=lg.rec.odds, currency=lg.rec.currency, max_stake=lg.rec.boost_max_stake)
            for lg in deal.legs]
    return split(amount_ngn, legs, fx)


def split_lines(deal, sp, fx_live: bool) -> list[str]:
    lines = []
    for i, (lg, s) in enumerate(zip(deal.legs, sp.legs), 1):
        r = lg.rec
        amt = f"{usd(s.stake)} (≈{naira(s.stake_ngn)})" if r.currency == "USD" else naira(s.stake)
        pay = f" → pays {naira(s.payout_ngn)}"
        lines.append(f"{i}) {esc(r.book)}: {esc(r.label())} — {amt}{pay}")
    lines.append(f"Total {naira(sp.total_ngn)} · worst case {naira(sp.worst_profit_ngn)} "
                 f"({sp.worst_pct:+.2f}%) · best case {naira(sp.best_profit_ngn)}")
    if sp.scaled:
        lines.append("Stake boost max $%.0f: that leg is capped and the others scaled down to match." %
                     max(lg.rec.boost_max_stake or 0 for lg in deal.legs))
    if any(lg.rec.currency == "USD" for lg in deal.legs):
        lines.append(f"FX $1 = {naira(sp.fx)}" + ("" if fx_live else " (estimate: live rate unavailable)"))
    return lines


def sport_text(deal, bank: float, fx: float, fx_live: bool) -> str:
    d = deal.data
    head = "🚀 Boost arb" if deal.kind == "boost" else "🎯 Arb"
    if any(lg.rec.boosted and "not which side" in lg.rec.note for lg in deal.legs):
        head = "🚀 Possible boost arb"
    lines = [f"<b>{head} #{deal.num} · {deal.margin:+.2f}%</b>",
             f"{esc(deal.title)} ({esc(d['sport'])}{', ' + esc(d['tournament']) if d.get('tournament') else ''})",
             f"Starts {wat(deal.start_utc)}", esc(d["market_label"]), ""]
    for lg in deal.legs:
        r = lg.rec
        odds = f"{r.odds:.2f}"
        if r.boosted:
            odds += f" (boosted from {r.orig_odds:.2f}, max ${r.boost_max_stake:.0f})"
        lines.append(f"• <a href=\"{esc(r.url, quote=True)}\">{esc(r.book)}</a>: {esc(r.label())} @ {odds}")
    sp = sport_split(deal, bank, fx)
    lines += ["", f"<b>Split for {naira(bank)}</b>"] + split_lines(deal, sp, fx_live)
    notes = list(d.get("notes", [])) + sorted({lg.rec.note for lg in deal.legs if lg.rec.note})
    if notes:
        lines += [""] + [f"ℹ️ {esc(n)}" for n in notes]
    lines += ["", RISK_SPORT]
    return "\n".join(lines)


def cex_text(deal) -> str:
    c = deal.data
    st = c.get("status") or {}
    wfee = f"{usd(c['wfee_usd'])}{' (estimate)' if c.get('wfee_est', True) else ''}"
    return "\n".join([
        f"<b>💱 CEX gap #{deal.num} · net {deal.margin:+.2f}%</b>",
        f"{esc(c['coin'])}/USDT",
        f"• Buy on {esc(c['buy'])} @ {c['ask']:.8g} (top ask depth ≈{usd((c['ask_sz'] or 0) * c['ask'])})",
        f"• Sell on {esc(c['sell'])} @ {c['bid']:.8g} (top bid depth ≈{usd((c['bid_sz'] or 0) * c['bid'])})",
        f"Gross {c['gross']:.2f}% − taker fees {c['fee_pct']:.2f}% − withdrawal {wfee}",
        f"For {usd(c['bank_usd'])}: ≈{c['qty']:.6g} {esc(c['coin'])}, net ≈{usd(c['profit_usd'])}",
        "Transfer status: " + (", ".join(f"{esc(k)} {esc(v)}" for k, v in st.items()) or "unverified"),
        "", RISK_CEX])


def p2p_text(deal) -> str:
    s = deal.data
    b, x = s["buy"], s["sell"]
    return "\n".join([
        f"<b>🇳🇬 P2P spread #{deal.num} · net {deal.margin:+.2f}%</b>",
        f"• Buy USDT on <a href=\"{esc(b['url'], quote=True)}\">{esc(b['platform'])}</a> from {esc(b['name'])} "
        f"@ {naira(b['price'])} ({b['rate']:.0f}% done, {b['orders']} orders, limits {naira(b['min'])}–{naira(b['max'])})",
        f"• Sell USDT on <a href=\"{esc(x['url'], quote=True)}\">{esc(x['platform'])}</a> to {esc(x['name'])} "
        f"@ {naira(x['price'])} ({x['rate']:.0f}% done, {x['orders']} orders, limits {naira(x['min'])}–{naira(x['max'])})",
        f"For {naira(s['bank_ngn'])}: ≈{s['usdt']:.2f} USDT → {naira(s['proceeds'])}, net ≈{naira(s['profit'])} "
        f"(fees {config.P2P_FEE:.2f}%/side)",
        "", RISK_P2P])


def nft_text(deal) -> str:
    r = deal.data
    return "\n".join([
        f"<b>🖼 NFT gap #{deal.num} · net {deal.margin:+.2f}%</b>",
        f"<a href=\"{esc(r['url'], quote=True)}\">{esc(r['name'])}</a>",
        f"• Floor listing {r['floor']:.4f} SOL (+{r['fee_pct']:.1f}% fee est.) = {r['cost']:.4f} SOL",
        f"• Best funded pool bid {r['bid']:.4f} SOL (−{r['fee_pct']:.1f}% fee est., −{r['royalty_pct']:.2f}% royalty)"
        f" = {r['proceeds']:.4f} SOL",
        "Same-marketplace check (Magic Eden). OpenSea/Blur unavailable without API keys.",
        "", RISK_NFT])


def deal_text(deal, bank: float, fx: float, fx_live: bool) -> str:
    if deal.kind in ("sport", "boost"):
        return sport_text(deal, bank, fx, fx_live)
    return {"cex": cex_text, "p2p": p2p_text, "nft": nft_text}[deal.kind](deal)
