"""MSport NG public JSON (Betradar ids). Needs header operId: 2 (Nigeria). Returns the next ~50 events per sport."""
from __future__ import annotations

from books.base import BR_MARKETS, BR_OUTCOMES, OU_LINE, Book, ms_to_dt, slug_us
from models import OddsRec

BASE = "https://www.msport.com/api/ng/facts-center/query/frontend/all-matches/next-7-days?sportId="
SPORT_IDS = {"football": "sr:sport:1", "mma": "sr:sport:117", "tennis": "sr:sport:5", "basketball": "sr:sport:2",
             "boxing": "sr:sport:10"}
SPORT_NAME = {"football": "Soccer", "mma": "MMA", "tennis": "Tennis", "basketball": "Basketball", "boxing": "Boxing"}


def event_url(sport, ev):
    return (f"https://www.msport.com/ng/web/sports/{SPORT_NAME[sport]}/{slug_us(ev.get('category'))}_"
            f"{slug_us(ev.get('tournament'))}/{slug_us(ev['homeTeam'])}_vs_{slug_us(ev['awayTeam'])}/{ev['eventId']}")


def parse(sport, payload):
    if payload.get("bizCode") != 10000:
        raise RuntimeError(str(payload.get("message"))[:120])
    out = []
    for ev in (payload.get("data") or {}).get("events") or []:
        if ev.get("status") not in (0, None):
            continue
        start = ms_to_dt(ev["startTime"])
        url = event_url(sport, ev)
        for m in ev.get("markets") or []:
            mk = BR_MARKETS.get(str(m.get("id")))
            if not mk or m.get("status") not in (0, None):
                continue
            line = ""
            if mk == "OU":
                if m.get("specifiers") != f"total={OU_LINE}":
                    continue
                line = OU_LINE
            elif m.get("specifiers"):
                continue
            for o in m.get("outcomes") or []:
                oc = BR_OUTCOMES[mk].get(str(o.get("id")))
                if not oc or not o.get("isActive"):
                    continue
                odds = float(o["odds"])
                if odds > 1.0:
                    out.append(OddsRec("MSport", ev["eventId"], sport, ev["homeTeam"], ev["awayTeam"], start, mk,
                                       line, oc, odds, url=url, currency="NGN", tournament=ev.get("tournament", "")))
    return out


class MSport(Book):
    name = "MSport"

    async def fetch(self, http, sports=None):
        recs = []
        for sport in sports or self.sports:
            recs += parse(sport, await http.get(BASE + SPORT_IDS[sport], headers={"operId": "2"}))
        return recs
