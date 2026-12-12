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
RISK_SPORT = ("⚠️ <i>Place the boosted/rarer leg first and confirm it's accepted. Odds move; "
              "books may limit accounts that arb. Not financial advice.</i>")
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
        return "Boosted price is an estimate. Confirm it on the Stake slip."
    return n[:1].upper() + n[1:]


def split_lines(deal, sp, fx_live: bool, links: bool = True) -> list[str]:
    """Numbered legs (boosted leg first, since it goes on first), each with book, pick and a
    padded `amount @ odds`, then one money line and one facts line."""
    pairs = sorted(zip(deal.legs, sp.legs), key=lambda p: not p[0].rec.boosted)
    amts = [_amt(lg.rec.currency, s.stake) for lg, s in pairs]
    odds = [f"{lg.rec.odds:.2f}" for lg, _ in pairs]
    w, wo = max(map(len, amts)), max(map(len, odds))
    lines = [RULE]
    for i, ((lg, s), a, o) in enumerate(zip(pairs, amts, odds)):
        r = lg.rec
        book = link(r.book, r.url) if links else esc(r.book)
        lines.append(f"{NUMS[i] if i < len(NUMS) else '▸'} <b>{book}</b>{' 🚀' if r.boosted else ''} · {esc(r.label())}")
        extra = f" ≈{naira(s.stake_ngn)}" if r.currency == "USD" else ""
        lines.append(f"      <code>{esc(a.rjust(w))} @ {o.rjust(wo)}</code>{extra}")
    lines.append(RULE)
    lines.append(f"💰 Bet {code(naira(sp.total_ngn))} → worst case <b>{esc(signed_naira(sp.worst_profit_ngn))}</b> "
                 f"({sp.worst_pct:+.2f}%), best {esc(signed_naira(sp.best_profit_ngn))}")
    facts = []
    for lg in deal.legs:
        if lg.rec.boosted and lg.rec.orig_odds:
            facts.append(f"🚀 from {lg.rec.orig_odds:.2f}" + (f", max ${lg.rec.boost_max_stake:.0f}"
                                                            if lg.rec.boost_max_stake else ""))
    if any(lg.rec.currency == "USD" for lg in deal.legs):
        facts.append(f"💵 $1 = {naira(sp.fx)}" + ("" if fx_live else " <i>(estimate)</i>"))
    if facts:
        lines.append(" · ".join(facts))
    if sp.scaled:
        lines.append("ℹ️ Stake leg is at its boost cap, so the other leg was scaled down to match (capped).")
    if not fx_live and any(lg.rec.currency == "USD" for lg in deal.legs):
        lines.append("ℹ️ <i>Exchange rate is an estimate, live rate unavailable.</i>")
    return lines


def _ctx(deal) -> str:
    d = deal.data
    sp = d["sport"]
    tour = d.get("tournament") or (sp.upper() if sp in ("mma", "nba") else sp.title())
    tour = tour.split(":")[0].strip()
    market = (d["market_label"] or "").split(" (")[0].strip()
    parts = [x for x in (tour, market) if x]
    return f"{SPORT_ICON.get(sp, '🏟')} " + esc(" · ".join(parts))


def _notes(deal) -> list[str]:
    d = deal.data
    notes = list(d.get("notes", [])) + sorted({lg.rec.note for lg in deal.legs if lg.rec.note})
    return [f"ℹ️ {esc(_short_note(n))}" for n in dict.fromkeys(notes)]


def sport_text(deal, bank: float, fx: float, fx_live: bool) -> str:
    head = "🚀 Boost arb" if deal.kind == "boost" else "🎯 Arb"
    if any(lg.rec.boosted and "not which side" in lg.rec.note for lg in deal.legs):
        head = "🚀 Possible boost arb"
    sp = sport_split(deal, bank, fx)
    lines = [f"<b>{head} #{deal.num} · {deal.margin:+.2f}%</b>",
             f"<b>{esc(deal.title)}</b>",
             _ctx(deal),
             f"🕒 {wat(deal.start_utc)}"]
    lines += split_lines(deal, sp, fx_live)
    lines += _notes(deal)
    lines += [RISK_SPORT]
    return "\n".join(lines)


def split_text(deal, amt: float, fx: float, fx_live: bool) -> str:
    sp = sport_split(deal, amt, fx)
    return "\n".join([f"<b>🧮 Split #{deal.num} · {naira(amt)}</b>",
                      f"<b>{esc(deal.title)}</b>",
                      f"🕒 {wat(deal.start_utc)}"]
                     + split_lines(deal, sp, fx_live) + [RISK_SPORT])


def deals_index(deals, bank: float) -> str:
    """One compact list before the deal cards, so /deals reads like a menu."""
    icons = {"sport": "🎯", "boost": "🚀", "cex": "💱", "p2p": "🇳🇬", "nft": "🖼"}
    lines = [f"<b>📊 {len(deals)} open deal{'s' if len(deals) != 1 else ''}</b> · bank {code(naira(bank))}", ""]
    for d in deals:
        when = ""
        if getattr(d, "start_utc", None) is not None:
            when = " · " + d.start_utc.astimezone(TZ).strftime("%a %H:%M")
        title = d.title.replace(" vs ", " v ")
        if len(title) > 34:
            title = title[:33] + "…"
        lines.append(f"{icons.get(d.kind, '•')} <code>#{d.num} {d.margin:+6.2f}%</code> {esc(title)}{when}")
    lines += ["", "<i>Details below, best first. Times are WAT.</i>"]
    return "\n".join(lines)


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
