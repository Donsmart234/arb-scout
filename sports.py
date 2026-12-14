"""Group odds from all books into events and find pure arbs and Stake boost arbs."""
from __future__ import annotations

import itertools
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import config
from arb import margin_pct
from matching import same_event
from models import OUTCOMES, SWAP, Deal, Leg, MARKET_LABEL, OddsRec


class Event:
    _ids = itertools.count(1)

    def __init__(self, rec: OddsRec):
        self.id = rec.event_key or f"ev{next(self._ids)}"
        self.key = rec.event_key
        self.sport, self.home, self.away, self.start = rec.sport, rec.home, rec.away, rec.start_utc
        self.tournament = rec.tournament
        self.recs: list[OddsRec] = []


def _swap(r: OddsRec) -> OddsRec:
    if r.market in ("1X2", "WIN2", "WIN3") and r.outcome in SWAP:
        return replace(r, outcome=SWAP[r.outcome], home=r.away, away=r.home)
    return replace(r, home=r.away, away=r.home)


def group_events(recs: list[OddsRec]) -> list[Event]:
    by_key: dict[str, Event] = {}
    loose: list[OddsRec] = []
    # Betradar-keyed books first (they define the canonical home/away)
    for r in recs:
        if r.event_key:
            ev = by_key.get(r.event_key)
            if ev is None:
                ev = by_key[r.event_key] = Event(r)
            ev.recs.append(r)
        else:
            loose.append(r)
    events = list(by_key.values())
    cache: dict[tuple, tuple] = {}
    for r in loose:
        ck = (r.book, r.sport, r.home, r.away, r.start_utc)
        if ck not in cache:
            found = (None, None)
            for ev in events:
                if ev.sport != r.sport:
                    continue
                how = same_event(ev.home, ev.away, ev.start, r.home, r.away, r.start_utc, sport=r.sport,
                                 league1=ev.tournament or "", league2=r.tournament or "")
                if how:
                    found = (ev, how)
                    break
            if found[0] is None:
                ev = Event(r)
                events.append(ev)
                found = (ev, "same")
            cache[ck] = found
        ev, how = cache[ck]
        ev.recs.append(_swap(r) if how == "swapped" else r)
    return events


def in_window(start: datetime, now: datetime) -> bool:
    return now + timedelta(minutes=config.MIN_START_MIN) <= start <= now + timedelta(hours=config.MAX_START_H)


def _best(recs, outcome, exclude_books=()):
    c = [r for r in recs if r.outcome == outcome and not r.boosted and r.book not in exclude_books]
    return max(c, key=lambda r: r.odds) if c else None


def find_arbs(events: list[Event], now: datetime | None = None, min_margin: float = 0.0) -> list[Deal]:
    now = now or datetime.now(timezone.utc)
    deals = []
    for ev in events:
        if not in_window(ev.start, now):
            continue
        markets = {}
        for r in ev.recs:
            markets.setdefault((r.market, r.line), []).append(r)
        has_win3 = any(m == "WIN3" for m, _ in markets)
        for (mk, line), recs in markets.items():
            outs = OUTCOMES[mk]
            notes = []
            if mk == "WIN2" and has_win3:
                notes.append("Some books price this fight 3-way (with a draw); those are not mixed in. "
                             "2-way stakes are refunded on a draw.")
            # pure arb
            legs = [_best(recs, o) for o in outs]
            if all(legs) and len({lg.book for lg in legs}) >= 2:
                m = margin_pct([lg.odds for lg in legs])
                if m >= min_margin:
                    deals.append(_deal("sport", ev, mk, line, legs, m, notes))
            # boost arbs: one boosted Stake leg + best prices elsewhere for the other outcomes
            best_boost = None
            for b in (r for r in recs if r.boosted):
                others = [_best(recs, o, exclude_books=(b.book,)) for o in outs if o != b.outcome]
                if not all(others):
                    continue
                lg = sorted([b] + others, key=lambda r: outs.index(r.outcome))
                m = margin_pct([x.odds for x in lg])
                if m >= min_margin and (best_boost is None or m > best_boost[1]):
                    best_boost = (lg, m)
            if best_boost:
                deals.append(_deal("boost", ev, mk, line, best_boost[0], best_boost[1], notes))
    deals.sort(key=lambda d: -d.margin)
    return deals


def display_name(n: str) -> str:
    """'Pereira, Alex' -> 'Alex Pereira' (Betradar player format)."""
    if n.count(",") == 1:
        last, first = (x.strip() for x in n.split(","))
        if first and last:
            return f"{first} {last}"
    return n


def _deal(kind, ev, mk, line, legs, m, notes) -> Deal:
    title = f"{display_name(ev.home)} vs {display_name(ev.away)}"
    d = Deal(kind=kind, key=f"{kind}|{ev.id}|{mk}|{line}", margin=m, title=title, start_utc=ev.start,
             legs=[Leg(rec=r) for r in legs],
             data={"sport": ev.sport, "market": mk, "line": line, "event_id": ev.id, "tournament": ev.tournament,
                   "market_label": MARKET_LABEL[mk] + (f" {line}" if line else ""), "notes": list(notes)})
    if m > (40 if kind == "boost" else 15):
        d.data["notes"].append("Unusually high margin: double-check it is the same event and market on each book.")
    return d
