"""Nairabet: its sportsbook is an Altenar widget. Public JSON at sb2frontend-altenar2.biahosted.com/api/widget/
GetEvents?integration=nairabet&sportId=<altenar sport>: events, markets, odds, competitors as flat lists.
Market typeIds follow Betradar (1 = 1X2, 18 = Total with sv "2.5", 29 = BTTS, 186/219 = winner) and odd typeIds
too (1/2/3, 12/13 over/under, 74/76 yes/no). extId is the feed provider's id, not Betradar, so events join by
names + start time. startDate is "Sun 2026-12-13 3:00 PM WAT (UTC+01:00)" or ISO "2026-12-14T20:00:00Z"
(depends on request headers); parse_start takes both, plus epoch ms."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from books.base import OU_LINE, Book
from models import OddsRec

BASE = ("https://sb2frontend-altenar2.biahosted.com/api/widget/GetEvents?culture=en-GB&timezoneOffset=-60"
        "&integration=nairabet&deviceType=1&numFormat=en-GB&countryCode=NG&eventCount=0&sportId={sid}")
SPORT_IDS = {"football": 66, "tennis": 68, "basketball": 67, "boxing": 71, "mma": 84}
WIN_TYPES = {186, 219}
ODD_1X2 = {1: "1", 2: "X", 3: "2"}
ODD_OU = {12: "O", 13: "U"}
ODD_BTTS = {74: "Y", 76: "N"}
ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}")
DATE_RE = re.compile(r"(\d{4}-\d{2}-\d{2}) (\d{1,2}:\d{2} [AP]M).*\(UTC([+-]\d{2}):(\d{2})\)")


def parse_start(s) -> datetime | None:
    """Start time as aware UTC. Accepts the WAT text form ("Sun 2026-12-13 3:00 PM WAT (UTC+01:00)"), ISO 8601
    with or without a zone (no zone = UTC; the live feed sends "2026-12-14T20:00:00Z" to some clients) and epoch
    seconds/milliseconds. Anything else gives None, so the event is skipped rather than mistimed."""
    if s is None or isinstance(s, bool):
        return None
    if isinstance(s, (int, float)) or (isinstance(s, str) and s.strip().isdigit()):
        v = float(s)
        if v > 1e11:          # epoch ms
            v /= 1000.0
        try:
            return datetime.fromtimestamp(v, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    txt = str(s).strip()
    m = DATE_RE.search(txt)
    if m:
        try:
            local = datetime.strptime(f"{m.group(1)} {m.group(2)}", "%Y-%m-%d %I:%M %p")
        except ValueError:
            return None
        sign = -1 if m.group(3).startswith("-") else 1
        off = timedelta(hours=int(m.group(3).lstrip("+-")), minutes=int(m.group(4))) * sign
        return (local - off).replace(tzinfo=timezone.utc)
    if ISO_RE.match(txt):
        try:
            d = datetime.fromisoformat(txt.replace("Z", "+00:00").replace(" ", "T", 1))
        except ValueError:
            return None
        return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)
    return None


def parse(sport: str, payload: dict) -> list[OddsRec]:
    odds = {o["id"]: o for o in payload.get("odds") or []}
    markets = {m["id"]: m for m in payload.get("markets") or []}
    comps = {c["id"]: c.get("name", "") for c in payload.get("competitors") or []}
    champs = {c["id"]: c.get("name", "") for c in payload.get("champs") or []}
    out = []
    for ev in payload.get("events") or []:
        if ev.get("status") not in (0, None):
            continue
        cids = ev.get("competitorIds") or []
        if len(cids) == 2 and cids[0] in comps and cids[1] in comps:
            home, away = comps[cids[0]], comps[cids[1]]
        elif " vs. " in str(ev.get("name", "")):
            home, away = [x.strip() for x in ev["name"].split(" vs. ", 1)]
        else:
            continue
        start = parse_start(ev.get("startDate"))
        if not start:
            continue
        url = f"https://nairabet.com/sports#/event/{ev['id']}"
        for mid in ev.get("marketIds") or []:
            m = markets.get(mid)
            if not m:
                continue
            t, line, table, mk = m.get("typeId"), "", None, None
            enhanced = "enhanced" in str(m.get("name", "")).lower()
            if t == 1 and sport == "football":
                mk, table = "1X2", ODD_1X2
            elif t == 18 and sport == "football" and str(m.get("sv")) == OU_LINE:
                mk, table, line = "OU", ODD_OU, OU_LINE
            elif t == 29 and sport == "football":
                mk, table = "BTTS", ODD_BTTS
            elif t in WIN_TYPES and sport != "football":
                mk, table = "WIN2", {1: "1", 3: "2"}
            if not mk:
                continue
            for oid in m.get("oddIds") or []:
                o = odds.get(oid)
                if not o or o.get("oddStatus") not in (0, None):
                    continue
                oc = table.get(o.get("typeId"))
                try:
                    price = float(o.get("price"))
                except (TypeError, ValueError):
                    continue
                if oc and price > 1.0:
                    out.append(OddsRec("Nairabet", None, sport, home, away, start, mk, line, oc, price, url=url,
                                       currency="NGN", tournament=champs.get(ev.get("champId"), ""),
                                       note="Enhanced price: may carry a stake limit. Confirm it on the site"
                                       if enhanced else ""))
    return out


class Nairabet(Book):
    name = "Nairabet"

    async def fetch(self, http, sports=None):
        recs = []
        for sport in sports or self.sports:
            recs += parse(sport, await http.get(BASE.format(sid=SPORT_IDS[sport])))
        return recs
