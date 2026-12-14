"""Owner review queue -> published plays.

Every scan result lands in the owner's review queue. Only deals the owner publishes reach members ("Plays").
A published play is live only while its prices are fresh (checked within FRESH_S, the 20-minute rule); after
that it shows as Expired and can't be opened. Skipped deals never reach members.

state["plays"] = {deal_key: {"status": "published"|"skipped", "at": ts, "title", "sport", "start", "margin"}}
"""
from __future__ import annotations

import time
from datetime import datetime

FRESH_S = 20 * 60
KEEP_S = 40 * 86400       # long enough for lapse nudges and monthly stats
FEED_S = 24 * 3600
SPORT_KINDS = ("sport", "boost")


def book(state) -> dict:
    d = state.data.get("plays")
    if not isinstance(d, dict):
        d = {}
        state.data["plays"] = d
    return d


def checked_at(d, scanner) -> float:
    """When this deal's prices were last read (Deal.found_at: set on every scan and every odds re-check)."""
    t = getattr(d, "checked_at", None)
    if t:
        return float(t)
    fa = getattr(d, "found_at", None)
    if fa is not None:
        return fa.timestamp()
    at = (getattr(scanner, "last_scan", None) or {}).get("at")
    try:
        return datetime.fromisoformat(at).timestamp()
    except (TypeError, ValueError):
        return time.time()


def fresh(d, scanner, now: float | None = None) -> bool:
    return (now or time.time()) - checked_at(d, scanner) <= FRESH_S


def status(state, d) -> str:
    e = book(state).get(d.key)
    return e["status"] if e else "new"


def _prune(state, now):
    b = book(state)
    for k in [k for k, v in b.items() if now - float(v.get("at") or 0) > KEEP_S]:
        del b[k]


def publish(state, d, scanner, now: float | None = None) -> dict:
    now = now or time.time()
    if d.kind not in SPORT_KINDS:
        raise ValueError("only sports deals can be published")
    if not fresh(d, scanner, now):
        raise ValueError("prices are over 20 min old. Re-check the odds first")
    from scanner import edge_cap, is_suspect
    if is_suspect(d):
        raise ValueError(f"edge over {edge_cap(d):g}% looks wrong (different events or a bad price); "
                         "not published")
    if status(state, d) == "published":
        raise ValueError("already published")
    _prune(state, now)
    e = {"status": "published", "at": now, "title": d.title, "sport": (d.data or {}).get("sport", ""),
         "start": d.start_utc.isoformat() if getattr(d, "start_utc", None) else None, "margin": round(d.margin, 2)}
    book(state)[d.key] = e
    return e


def skip(state, d, now: float | None = None) -> dict:
    now = now or time.time()
    _prune(state, now)
    e = {"status": "skipped", "at": now, "title": d.title}
    book(state)[d.key] = e
    return e


def live(state, scanner, now: float | None = None) -> list:
    """What members may see right now: published, still in the latest results, prices fresh, above the min."""
    now = now or time.time()
    m = float(state["min"])
    b = book(state)
    return [d for d in scanner.deals
            if d.kind in SPORT_KINDS and d.margin >= m and (b.get(d.key) or {}).get("status") == "published"
            and fresh(d, scanner, now)]


def expired(state, scanner, now: float | None = None) -> list[dict]:
    """Published in the last 24 h but no longer live: shown to members as Expired, never as live."""
    now = now or time.time()
    live_keys = {d.key for d in live(state, scanner, now)}
    out = [dict(v, key=k) for k, v in book(state).items()
           if v.get("status") == "published" and k not in live_keys and now - float(v.get("at") or 0) <= FEED_S]
    return sorted(out, key=lambda v: -float(v["at"]))


def _same_start(a, b) -> bool:
    try:
        return abs(datetime.fromisoformat(str(a)).timestamp() - datetime.fromisoformat(str(b)).timestamp()) < 3600
    except (TypeError, ValueError):
        return a == b


def result_pct(state, title: str, start) -> float | None:
    """Settled result of a published play, as % of the amount staked, taken from the owner's recorded bet on the
    same match (Recap: auto-settled from scores or settled by hand). None until it's settled; void = 0."""
    for b in state.data.get("bets") or []:
        if b.get("title") != title or not _same_start(b.get("start"), start):
            continue
        if b.get("status") == "void":
            return 0.0
        if b.get("status") == "settled" and b.get("profit") is not None and float(b.get("total_ngn") or 0) > 0:
            return round(float(b["profit"]) / float(b["total_ngn"]) * 100, 3)
    return None


def published_since(state, since: float, until: float | None = None) -> list[dict]:
    until = until or time.time()
    return [dict(v, key=k) for k, v in book(state).items()
            if v.get("status") == "published" and since <= float(v.get("at") or 0) <= until]
