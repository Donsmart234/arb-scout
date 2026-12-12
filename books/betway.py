"""Betway NG public sportsapi JSON. eventId is the Betradar match id (verified 2026-12-12 against MSport)."""
from __future__ import annotations

from datetime import datetime, timezone
from urllib.parse import quote

from books.base import Book
from models import OddsRec

BASE = "https://www.betway.com.ng/sportsapi/br/v1/BetBook/Upcoming/?countryCode=NG&cultureCode=en-US&isEsport=false"
# (betway sportId, market type, our market, pages of 100)
PLAN = {"football": [("soccer", "[Win/Draw/Win]", "1X2", 2), ("soccer", "[Both Teams To Score]", "BTTS", 1)],
        "tennis": [("tennis", "[Match Winner]", "WIN2", 1)]}


def parse(sport: str, market: str, payload: dict) -> list[OddsRec]:
    evs = {e["eventId"]: e for e in payload.get("events") or []
           if e.get("isActive") and not e.get("isLive") and not str(e.get("regionId", "")).startswith("e")}
    mkts = {m["marketId"]: m for m in payload.get("markets") or [] if m.get("isActive") and not m.get("isSuspended")}
    prices = {p["outcomeId"]: p.get("priceDecimal") for p in payload.get("prices") or []}
    out = []
    for o in payload.get("outcomes") or []:
        ev = evs.get(o.get("eventId"))
        m = mkts.get(o.get("marketId"))
        if not ev or not m or not o.get("isTradingActive", True):
            continue
        name = (o.get("name") or "").strip()
        if market in ("1X2", "WIN2"):
            oc = "1" if name == ev["homeTeam"] else "2" if name == ev["awayTeam"] else \
                 "X" if name.lower() == "draw" and market == "1X2" else None
        else:
            oc = {"yes": "Y", "no": "N"}.get(name.lower())
        odds = prices.get(o.get("outcomeId"))
        if not oc or not odds or float(odds) <= 1.0:
            continue
        url = (f"https://www.betway.com.ng/event/{ev['sportId']}/{quote(ev.get('regionId', ''))}/"
               f"{quote(ev.get('leagueId', ''))}/{ev['eventId']}")
        out.append(OddsRec("Betway", f"sr:match:{ev['eventId']}", sport, ev["homeTeam"], ev["awayTeam"],
                           datetime.fromtimestamp(ev["expectedStartEpoch"], tz=timezone.utc), market, "", oc,
                           float(odds), url=url, currency="NGN", tournament=ev.get("league", "")))
    return out


class Betway(Book):
    name = "Betway"

    async def fetch(self, http, sports=None):
        recs = []
        for sport in sports or self.sports:
            for sid, mtype, mk, pages in PLAN.get(sport, []):
                for p in range(pages):
                    data = await http.get(f"{BASE}&sportId={sid}&marketTypes={quote(mtype, safe='')}"
                                          f"&Skip={p * 100}&Take=100")
                    recs += parse(sport, mk, data)
                    if data.get("isFinalPage"):
                        break
        return recs
