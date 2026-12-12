"""SportyBet NG public JSON (Betradar ids)."""
from __future__ import annotations

import asyncio
from urllib.parse import quote

from books.base import BR_MARKETS, BR_OUTCOMES, OU_LINE, Book, ms_to_dt, slug_us
from models import OddsRec
from net import Blocked

BASE = "https://www.sportybet.com/api/ng/factsCenter/pcUpcomingEvents"
SPORT_IDS = {"football": ("sr:sport:1", "1,18,29", 3), "mma": ("sr:sport:117", "186", 1),
             "tennis": ("sr:sport:5", "186", 2), "basketball": ("sr:sport:2", "219", 1),
             "boxing": ("sr:sport:10", "186", 1)}
URL_SPORT = {"football": "football", "mma": "mma", "tennis": "tennis", "basketball": "basketball", "boxing": "boxing"}


def event_url(sport, ev) -> str:
    cat = ev.get("sport", {}).get("category", {})
    tour = cat.get("tournament", {})
    return (f"https://www.sportybet.com/ng/sport/{URL_SPORT[sport]}/{slug_us(cat.get('name'))}/"
            f"{slug_us(tour.get('name'))}/{slug_us(ev['homeTeamName'])}_vs_{slug_us(ev['awayTeamName'])}/"
            f"{ev['eventId']}")


def parse(sport: str, payload: dict) -> list[OddsRec]:
    if payload.get("bizCode") == 19411:
        raise Blocked("rate limited")
    out = []
    for t in (payload.get("data") or {}).get("tournaments", []):
        for ev in t.get("events", []):
            if ev.get("status") not in (0, None):
                continue
            start = ms_to_dt(ev["estimateStartTime"])
            url = event_url(sport, ev)
            for m in ev.get("markets", []):
                mk = BR_MARKETS.get(str(m.get("id")))
                if not mk or m.get("status") not in (0, None):
                    continue
                line = ""
                if mk == "OU":
                    if m.get("specifier") != f"total={OU_LINE}":
                        continue
                    line = OU_LINE
                for o in m.get("outcomes", []):
                    oc = BR_OUTCOMES[mk].get(str(o.get("id")))
                    if not oc or not o.get("isActive"):
                        continue
                    try:
                        odds = float(o["odds"])
                    except (TypeError, ValueError, KeyError):
                        continue
                    if odds <= 1.0:
                        continue
                    out.append(OddsRec("SportyBet", ev["eventId"], sport, ev["homeTeamName"], ev["awayTeamName"],
                                       start, mk, line, oc, odds, url=url, currency="NGN",
                                       tournament=t.get("name", "")))
    return out


EVENTS = "https://www.sportybet.com/api/ng/factsCenter/pcEvents"
VIEWALL_BATCH = 10
VIEWALL_MAX_BATCHES = 2


def truncated_tournaments(payload) -> list[str]:
    """Tournaments the listing cut at 10 events (showViewAll) - fetched in full via pcEvents."""
    return [t["id"] for t in (payload.get("data") or {}).get("tournaments", []) if t.get("showViewAll")]


def parse_events(sport, payload) -> list[OddsRec]:
    """pcEvents returns data = [tournament, ...] with the same event schema."""
    if payload.get("bizCode") == 19411:
        raise Blocked("rate limited")
    return parse(sport, {"bizCode": payload.get("bizCode"), "data": {"tournaments": payload.get("data") or []}})


class SportyBet(Book):
    name = "SportyBet"

    async def _call(self, http, method, url, body=None):
        for attempt in range(2):              # one polite retry on the burst limiter, never more
            data = await (http.get(url) if method == "GET" else http.post(url, body))
            if getattr(http, "replay", False):
                return data
            await asyncio.sleep(1.5)
            if data.get("bizCode") != 19411:
                return data
            await asyncio.sleep(6)
        return data

    async def fetch(self, http, sports=None):
        recs = []
        for sport in sports or self.sports:
            sid, mids, pages = SPORT_IDS[sport]
            cut = []
            for page in range(1, pages + 1):
                url = (f"{BASE}?sportId={quote(sid)}&marketId={quote(mids)}&pageSize=100&pageNum={page}&option=1")
                data = await self._call(http, "GET", url)
                recs += parse(sport, data)
                cut += truncated_tournaments(data)
                total = (data.get("data") or {}).get("totalNum", 0)
                if page * 100 >= total:
                    break
            full = []
            for i in range(0, min(len(cut), VIEWALL_BATCH * VIEWALL_MAX_BATCHES), VIEWALL_BATCH):
                body = [{"sportId": sid, "marketId": mids, "tournamentId": [[t] for t in cut[i:i + VIEWALL_BATCH]]}]
                full += parse_events(sport, await self._call(http, "POST", EVENTS, body))
            if full:   # replace the truncated tournaments' events with the full lists
                seen = {(r.event_key, r.market, r.line, r.outcome) for r in recs}
                recs += [r for r in full if (r.event_key, r.market, r.line, r.outcome) not in seen]
        return recs
