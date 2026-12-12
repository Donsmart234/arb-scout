"""Alert text. Plain, short, HTML parse mode. Never claims guaranteed profit beyond the maths shown."""
from __future__ import annotations

from datetime import datetime
from html import escape as esc
from zoneinfo import ZoneInfo

import config
from arb import SplitLeg, split

TZ = ZoneInfo(config.TZ)

# One emoji per line type, used everywhere:
#   🎯 arb · 🚀 boost arb · 💱 CEX gap · 🇳🇬 P2P spread · 🖼 NFT gap   (headline)
#   🕒 start time · ▸ a leg to place · 💵 FX · ℹ️ note · ⚠️ risk (italic, last line)
RISK_SPORT = ("⚠️ <i>Place the boosted/rarer leg first. Not risk-free: odds move and sites "
              "may limit accounts that do this. Not financial advice.</i>")
RISK_CEX = ("⚠️ <i>Prices move in seconds and transfers can stall. You need funds on both exchanges; "
            "same ticker can be a different token. Not financial advice.</i>")
RISK_P2P = ("⚠️ <i>P2P risk: scams, chargebacks, frozen accounts. Release USDT only after the naira lands "
            "from the named payer. Not financial advice.</i>")
RISK_NFT = ("⚠️ <i>Floors and pool bids move fast; the pool may drain before you sell. Fees are estimates. "
            "Not financial advice.</i>")


def naira(x: float) -> str:
    return f"-₦{-x:,.0f}" if x < 0 else f"₦{x:,.0f}"


def usd(x: float) -> str:
    return f"-${-x:,.2f}" if x < 0 else f"${x:,.2f}"


def signed_naira(x: float) -> str:
    return ("+" if x >= 0 else "") + naira(x)


def wat(dt: datetime) -> str:
    return dt.astimezone(TZ).strftime("%a %d %b, %H:%M WAT")


def code(x) -> str:
    return f"<code>{esc(str(x))}</code>"


def link(name: str, url: str) -> str:
    return f'<a href="{esc(url, quote=True)}">{esc(name)}</a>' if url else f"<b>{esc(name)}</b>"


def status_icon(ok, status: str = "") -> str:
    """✅ working · ⚠️ reachable but no data / unavailable / skipped · ⛔ blocked or failing · ▫️ not tried."""
    s = (status or "").lower()
    if ok:
        return "✅"
    if ok is None or s.startswith("not tried"):
        return "▫️"
    if "blocked" in s or "failed" in s or "error" in s:
        return "⛔"
    return "⚠️"


def sport_split(deal, amount_ngn: float, fx: float):
    legs = [SplitLeg(odds=lg.rec.odds, currency=lg.rec.currency, max_stake=lg.rec.boost_max_stake)
            for lg in deal.legs]
    return split(amount_ngn, legs, fx)


def _amt(cur: str, x: float) -> str:
    return usd(x) if cur == "USD" else naira(x)


RULE = "━━━━━━━━━━━━━━━━"
SPORT_ICON = {"mma": "🥊", "soccer": "⚽", "football": "⚽", "basketball": "🏀", "nba": "🏀", "tennis": "🎾",
              "ice-hockey": "🏒", "hockey": "🏒", "baseball": "⚾", "american-football": "🏈", "boxing": "🥊",
              "cricket": "🏏", "rugby": "🏉", "volleyball": "🏐", "table-tennis": "🏓"}
NUMS = ["1️⃣", "2️⃣", "3️⃣", "4️⃣"]


def _short_note(n: str) -> str:
    if n.startswith("boosted price estimated"):
        return "The boosted odds are my estimate. Make sure Stake shows them on your slip."
    return n[:1].upper() + n[1:]


def split_lines(deal, sp, fx_live: bool, links: bool = True) -> list[str]:
    """Plain-English steps: which site, how much, on whom, at what odds; then money in and money back."""
    pairs = sorted(zip(deal.legs, sp.legs), key=lambda p: not p[0].rec.boosted)
    lines = [RULE, "<b>👉 Place BOTH bets:</b>"]
    for i, (lg, s) in enumerate(pairs):
        r = lg.rec
        book = link(r.book, r.url) if links else f"<b>{esc(r.book)}</b>"
        amt = _amt(r.currency, s.stake)
        extra = f" (≈{naira(s.stake_ngn)})" if r.currency == "USD" else ""
        lines.append(f"{NUMS[i] if i < len(NUMS) else '▸'} On {book}{' 🚀' if r.boosted else ''}: bet "
                     f"<b>{esc(amt)}</b>{extra} on <b>{esc(r.label())}</b>")
        odd = f"      odds {r.odds:.2f}"
        if r.boosted and r.orig_odds:
            odd += f" (boosted from {r.orig_odds:.2f}" + (f", max ${r.boost_max_stake:.0f}" if r.boost_max_stake else "") + ")"
        lines.append(odd)
        lines.append(f"      if {esc(r.label())} wins → you get back {code(naira(s.payout_ngn))} "
                     f"({esc(signed_naira(s.payout_ngn - sp.total_ngn))})")
    lines.append(RULE)
    back = sp.total_ngn + sp.worst_profit_ngn
    lines.append(f"💰 You put in: {code(naira(sp.total_ngn))}")
    if sp.worst_profit_ngn >= 0:
        lines.append(f"✅ You get back at least: {code(naira(back))}")
        lines.append(f"📈 Profit: <b>{esc(signed_naira(sp.worst_profit_ngn))}</b> whoever wins "
                     f"(worst case {sp.worst_pct:+.2f}%, best {esc(signed_naira(sp.best_profit_ngn))})")
    else:
        lines.append(f"⚠️ worst case <b>{esc(signed_naira(sp.worst_profit_ngn))}</b> ({sp.worst_pct:+.2f}%)")
    if sp.scaled:
        lines.append("ℹ️ Stake only allows a small bet on the boost, so the other bet was made smaller to match (capped).")
    if any(lg.rec.currency == "USD" for lg in deal.legs):
        lines.append(f"💵 Using $1 = {naira(sp.fx)}" + ("" if fx_live else " <i>(live rate unavailable, estimate)</i>"))
    return lines


def _ctx(deal) -> str:
    d = deal.data
    sp = d["sport"]
    tour = d.get("tournament") or (sp.upper() if sp in ("mma", "nba") else sp.title())
    tour = tour.split(":")[0].strip()
    market = (d["market_label"] or "").split(" (")[0].strip()
    market = {"Winner": "Who wins", "Match result": "Match result (1X2)"}.get(market, market)
    parts = [x for x in (tour, market) if x]
    return f"{SPORT_ICON.get(sp, '🏟')} " + esc(" · ".join(parts))


def _notes(deal) -> list[str]:
    d = deal.data
    notes = list(d.get("notes", [])) + sorted({lg.rec.note for lg in deal.legs if lg.rec.note})
    return [f"• {esc(_short_note(n))}" for n in dict.fromkeys(notes)]


TIPS_SPORT = ["• Place bet 1️⃣ first, then 2️⃣. Check the odds on your slip match.",
              "• If the odds changed, tap 🔄 Check odds again before betting."]


def sport_text(deal, bank: float, fx: float, fx_live: bool) -> str:
    head = "🚀 Boost deal" if deal.kind == "boost" else "🎯 Sure-bet deal"
    if any(lg.rec.boosted and "not which side" in lg.rec.note for lg in deal.legs):
        head = "🚀 Possible boost deal"
    sp = sport_split(deal, bank, fx)
    lines = [f"<b>{head} #{deal.num} · {deal.margin:+.2f}%</b>",
             "<i>Bet on both sides on different sites, so you profit whoever wins.</i>",
             "",
             f"<b>{esc(deal.title)}</b>",
             _ctx(deal),
             f"🕒 {wat(deal.start_utc)}"]
    lines += split_lines(deal, sp, fx_live)
    lines += ["", "<b>Tips</b>"] + _notes(deal) + TIPS_SPORT + [RISK_SPORT]
    return "\n".join(lines)


def split_text(deal, amt: float, fx: float, fx_live: bool) -> str:
    sp = sport_split(deal, amt, fx)
    return "\n".join([f"<b>🧮 Split #{deal.num} · {naira(amt)}</b>",
                      f"<b>{esc(deal.title)}</b>",
                      f"🕒 {wat(deal.start_utc)}"]
                     + split_lines(deal, sp, fx_live)
                     + ["", "👇 <b>Tap each button to open that bet</b>, in order (1️⃣ then 2️⃣). "
                        "Find the name, type the amount, check the odds, then place it.", RISK_SPORT])


KEYCAPS = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣", "🔟"]


def by_start(deals):
    """Soonest first; deals with no start time (crypto) go last, best margin first among them."""
    far = datetime.max.replace(tzinfo=TZ)
    return sorted(deals, key=lambda d: (getattr(d, "start_utc", None) or far, -d.margin))


def _short_title(t: str, n: int = 32) -> str:
    t = t.replace(" vs ", " v ")
    return t if len(t) <= n else t[: n - 1] + "…"


def compact_line(i: int, d, bank: float, fx: float) -> list[str]:
    key = KEYCAPS[i] if i < len(KEYCAPS) else f"{i + 1}."
    if d.kind in ("sport", "boost"):
        sp = sport_split(d, bank, fx)
        icon = SPORT_ICON.get(d.data.get("sport"), "🏟")
        legs = sorted(d.legs, key=lambda lg: not lg.rec.boosted)
        picks = "\n".join(f"      ▸ {esc(lg.rec.book)}: <b>{esc(lg.rec.label())}</b> @ {lg.rec.odds:.2f}"
                            f"{' 🚀' if lg.rec.boosted else ''}" for lg in legs)
        return [f"{key} {icon} <b>{esc(_short_title(d.title))}</b> · {d.start_utc.astimezone(TZ).strftime('%a %d %b, %H:%M')}",
                picks,
                f"      💰 Profit <b>{esc(signed_naira(sp.worst_profit_ngn))}</b> on {naira(sp.total_ngn)} "
                f"({d.margin:+.1f}%)"]
    names = {"cex": "💱 CEX gap", "p2p": "🇳🇬 P2P spread", "nft": "🖼 NFT gap"}
    return [f"{key} {names.get(d.kind, d.kind)} · <b>{esc(_short_title(d.title))}</b>",
            f"      💰 Net <b>{d.margin:+.2f}%</b>"]


def deals_list(deals, bank: float, fx: float, title: str = "") -> str:
    """All deals in one message, soonest first. Pair with deals_kb() for the detail buttons."""
    n = len(deals)
    lines = [f"<b>{title or f'📊 {n} deal' + ('s' if n != 1 else '') + ' open'}</b>",
             "<i>Soonest first · Nigeria time · profit is the worst case on your bank.</i>", ""]
    lines[-1] = RULE
    for i, d in enumerate(deals):
        lines += compact_line(i, d, bank, fx) + [RULE]
    lines.append("👇 <b>Tap a number</b> for the full steps and bet links.")
    lines.append("<i>Odds move; check before betting. Not financial advice.</i>")
    return "\n".join(lines)


def deals_index(deals, bank: float) -> str:   # kept for callers/tests; same list without FX-based sizing
    return deals_list(deals, bank, 0.0)


def cex_text(deal) -> str:
    c = deal.data
    st = c.get("status") or {}
    wfee = f"{usd(c['wfee_usd'])}{' est.' if c.get('wfee_est', True) else ''}"
    bp, sp_ = f"{c['ask']:.8g}", f"{c['bid']:.8g}"
    w = max(len(bp), len(sp_))
    return "\n".join([
        f"<b>💱 CEX gap #{deal.num} · net {deal.margin:+.2f}%</b>",
        f"Net ≈<b>{esc(usd(c['profit_usd']))}</b> on {usd(c['bank_usd'])} · {esc(c['coin'])}/USDT",
        "",
        f"▸ Buy on <b>{esc(c['buy'])}</b>: <code>@ {bp.rjust(w)}</code>",
        f"   top ask depth ≈{usd((c['ask_sz'] or 0) * c['ask'])}",
        f"▸ Sell on <b>{esc(c['sell'])}</b>: <code>@ {sp_.rjust(w)}</code>",
        f"   top bid depth ≈{usd((c['bid_sz'] or 0) * c['bid'])}",
        "",
        f"Gross <code>{c['gross']:.2f}%</code> − fees {c['fee_pct']:.2f}% − withdrawal {wfee}",
        f"Size ≈{c['qty']:.6g} {esc(c['coin'])}",
        "ℹ️ Transfers: " + (", ".join(f"{esc(k)} {esc(v)}" for k, v in st.items()) or "unverified"),
        "", RISK_CEX])


def p2p_text(deal) -> str:
    s = deal.data
    b, x = s["buy"], s["sell"]
    bp, xp = naira(b["price"]), naira(x["price"])
    w = max(len(bp), len(xp))

    def side(verb, prep, a, p):
        return [f"▸ {verb} USDT on {link(a['platform'], a['url'])}: <code>@ {p.rjust(w)}</code> {prep} {esc(a['name'])}",
                f"   {a['rate']:.0f}% done · {a['orders']} orders · limits {naira(a['min'])}–{naira(a['max'])}"]
    return "\n".join([
        f"<b>🇳🇬 P2P spread #{deal.num} · net {deal.margin:+.2f}%</b>",
        f"Net ≈<b>{esc(naira(s['profit']))}</b> on {naira(s['bank_ngn'])}",
        ""] + side("Buy", "from", b, bp) + side("Sell", "to", x, xp) + [
        "",
        f"≈{s['usdt']:.2f} USDT → {code(naira(s['proceeds']))} · fees {config.P2P_FEE:.2f}%/side",
        "", RISK_P2P])


def nft_text(deal) -> str:
    r = deal.data
    a, b = f"{r['cost']:.4f}", f"{r['proceeds']:.4f}"
    w = max(len(a), len(b))
    return "\n".join([
        f"<b>🖼 NFT gap #{deal.num} · net {deal.margin:+.2f}%</b>",
        link(r["name"], r["url"]),
        "",
        f"▸ Buy floor: <code>{a.rjust(w)} SOL</code>",
        f"   listing {r['floor']:.4f} + {r['fee_pct']:.1f}% fee est.",
        f"▸ Sell to pool bid: <code>{b.rjust(w)} SOL</code>",
        f"   bid {r['bid']:.4f} − {r['fee_pct']:.1f}% fee est. − {r['royalty_pct']:.2f}% royalty",
        "",
        "ℹ️ Same-marketplace check (Magic Eden). OpenSea/Blur need API keys.",
        "", RISK_NFT])


def deal_text(deal, bank: float, fx: float, fx_live: bool) -> str:
    if deal.kind in ("sport", "boost"):
        return sport_text(deal, bank, fx, fx_live)
    return {"cex": cex_text, "p2p": p2p_text, "nft": nft_text}[deal.kind](deal)
