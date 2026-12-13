"""'How it works' preview for people who aren't paying members (bot /start and the Mini App).

Shows three vague steps, ONE example play and today's live plays as locked cards (sport only).
Non-members NEVER see how a play is built: no legs or picks, no bookmaker names or logos, no odds, no stake split,
no count of bookmakers. The example shows only sport/league, the match, its date and the result on a standard bank.
The example is never a live or current deal: it comes from a recorded play whose start time is past (event under
way or over, so its prices are long stale), or a static demo when none exists. It is always stamped
"Example, expired". Stakes are rescaled to a standard bank so the owner's own amounts never show."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from html import escape as esc

import config
import fmt

EXAMPLE_BANK = 10_000.0
MIN_AGE = timedelta(minutes=20)          # freshness rule: anything newer than this could still be live
SPORT_NAME = {"football": "Football", "soccer": "Football", "mma": "MMA", "tennis": "Tennis",
              "basketball": "Basketball", "boxing": "Boxing"}


def steps() -> list[tuple[str, str]]:
    b = config.BRAND
    return [(f"{b} finds an edge", "Our system spots rare opportunities in sports markets."),
            ("You get the play", "Exactly what to do, sized for your bankroll."),
            ("You place it yourself", f"{b} never places bets or holds your money.")]


def _dt(v):
    if not v:
        return None
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


DEMO = {"title": "Example City vs Sample United", "sport": "football", "tournament": "Example league",  # internal only
        "start": "2026-12-06T15:00:00+00:00", "demo": True, "status": "settled", "won": 0,
        "legs": [{"book": "Book A", "pick": "Example City", "odds": 2.10},
                 {"book": "Book B", "pick": "Draw or Sample United", "odds": 2.05}]}


def _scale(bet: dict) -> dict | None:
    legs = [lg for lg in (bet.get("legs") or []) if lg.get("odds")]
    if len(legs) < 2:
        return None
    try:
        inv = [1 / float(lg["odds"]) for lg in legs]
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    tot = sum(inv)
    out_legs = []
    for lg, w in zip(legs, inv):
        stake = round(EXAMPLE_BANK * w / tot)
        out_legs.append({"book": str(lg.get("book") or ""), "pick": str(lg.get("pick") or ""),
                         "odds": round(float(lg["odds"]), 2), "boosted": bool(lg.get("boosted")),
                         "stake_ngn": stake, "payout_ngn": round(stake * float(lg["odds"]))})
    worst = min(lg["payout_ngn"] for lg in out_legs) - EXAMPLE_BANK
    won = bet.get("won")
    result = None
    if bet.get("status") == "settled" and isinstance(won, int) and 0 <= won < len(out_legs):
        result = {"status": "won", "leg": won, "profit": out_legs[won]["payout_ngn"] - EXAMPLE_BANK}
    elif bet.get("status") == "void":
        result = {"status": "void", "profit": 0}
    st = _dt(bet.get("start"))
    return {"title": str(bet.get("title") or ""), "sport": str(bet.get("sport") or ""),
            "sport_name": SPORT_NAME.get(bet.get("sport"), str(bet.get("sport") or "Sport").title()),
            "tournament": str(bet.get("tournament") or ""), "start": st.isoformat() if st else None,
            "date": fmt.wat(st).rsplit(",", 1)[0] if st else "", "total_ngn": EXAMPLE_BANK,
            "worst": round(worst), "worst_pct": round(worst / EXAMPLE_BANK * 100, 1), "legs": out_legs,
            "result": result, "demo": bool(bet.get("demo"))}


PUBLIC_KEYS = ("title", "sport", "sport_name", "tournament", "date", "total_ngn", "profit", "pct", "void", "demo")


def public(ex: dict) -> dict:
    """What a non-member may see of the example: no legs, books, odds or stakes."""
    r = ex.get("result") or {}
    void = r.get("status") == "void"
    profit = 0 if void else (r.get("profit") if r.get("status") == "won" else ex["worst"])
    out = dict(ex, profit=round(profit), pct=round(profit / ex["total_ngn"] * 100, 1), void=void)
    return {k: out[k] for k in PUBLIC_KEYS}


def example(state, now: datetime | None = None) -> dict:
    """Public-safe example (see public())."""
    return public(_example(state, now))


def _example(state, now: datetime | None = None) -> dict:
    """Most recent recorded play whose event started at least MIN_AGE ago; settled ones first. Else the demo."""
    now = now or datetime.now(timezone.utc)
    cands = []
    for b in state.data.get("bets") or []:
        st = _dt(b.get("start"))
        if st is None or now - st < MIN_AGE:
            continue
        plain = not any(lg.get("boosted") for lg in b.get("legs") or [])   # promo-boosted results aren't typical
        cands.append((plain, b.get("status") == "settled", st, b))
    for *_, b in sorted(cands, key=lambda c: (c[0], c[1], c[2]), reverse=True):
        ex = _scale(b)
        if ex:
            return ex
    return _scale(DEMO)


def locked(state, scanner) -> list[dict]:
    """Live PUBLISHED plays, reduced to their sport. Nothing else leaves the server."""
    import plays
    out = []
    for d in fmt.by_start(plays.live(state, scanner))[:6]:
        sp = (getattr(d, "data", None) or {}).get("sport", "")
        out.append({"sport": SPORT_NAME.get(sp, (sp or "Sport").title())})
    return out


# ---------- bot text ----------

def steps_text() -> str:
    return "\n".join(f"<b>{i}. {esc(t)}</b>\n<i>{esc(d)}</i>" for i, (t, d) in enumerate(steps(), 1))


def example_text(ex: dict) -> str:
    icon = fmt.SPORT_ICON.get(ex["sport"], "🏟")
    head = f"<b>Example, expired</b>{' · ' + esc(ex['date']) if ex['date'] else ''}" + (" · demo" if ex["demo"] else "")
    lines = [head, f"{icon} <b>{esc(ex['title'])}</b>" + (f" · {esc(ex['tournament'])}" if ex["tournament"] else "")]
    if ex["void"]:
        lines.append("Result: void, stake returned")
    else:
        lines.append(f"Result: <b>{fmt.signed_naira(ex['profit'])}</b> on {fmt.naira(ex['total_ngn'])} "
                     f"({ex['pct']:+.1f}%)")
    lines.append("🔒 <i>Play details, members only</i>")
    return "\n".join(lines)


def locked_text(items: list[dict]) -> str:
    if not items:
        return "<i>No plays live this minute. Members get each new one the moment it appears.</i>"
    rows = [f"<b>{len(items)} play{'s' if len(items) != 1 else ''} live now</b>"]
    rows += [f"🔒 {esc(i['sport'])} · <i>Members only</i>" for i in items]
    return "\n".join(rows)
