"""BangBet NG: public POST https://bet-api.bangbet.com/api/bet/match/list (guest requests carry no token or
signature). Betradar ids ("sr:match:<id>") and Betradar market/outcome ids. One market group per request:
groupIndex comes from the response's marketGroupMenus (1x2, Over/Under, GG/NG for football; Winner otherwise).
Pages of 100 events sorted by start time. MMA and boxing aren't offered."""
from __future__ import annotations

from books.base import BR_MARKETS, BR_OUTCOMES, OU_LINE, Book, ms_to_dt
from models import OddsRec

URL = "https://bet-api.bangbet.com/api/bet/match/list"
SPORT_IDS = {"football": "sr:sport:1", "tennis": "sr:sport:5", "basketball": "sr:sport:2"}
PAGES = {"football": 2, "tennis": 1, "basketball": 1}
GROUPS = {"football": ("1x2", "over/under", "gg/ng"), "tennis": ("winner",), "basketball": ("winner",)}
OUTCOMES = {"1X2": {"1": "1", "2": "X", "3": "2"}, **{k: v for k, v in BR_OUTCOMES.items() if k != "1X2"}}


def body(sport: str, page: int, group_index: int) -> dict:
    return {"sportId": SPORT_IDS[sport], "producer": 3, "position": 17, "page": page, "pageSize": 100,
            "timeZone": "+1", "dataGroup": False, "sortType": 2, "country": "ng", "showMarket": True,
            "highLight": False, "groupIndex": group_index}


def group_indexes(sport: str, payload: dict) -> list[int]:
    menus = ((payload or {}).get("data") or {}).get("marketGroupMenus") or []
    want = GROUPS[sport]
    return [i for i, m in enumerate(menus) if str(m.get("name", "")).strip().lower() in want]


def parse(sport: str, payload: dict) -> list[OddsRec]:
    if (payload or {}).get("result") != 1:
        raise RuntimeError(str((payload or {}).get("info") or "bad response")[:80])
    out = []
    for ev in ((payload.get("data") or {}).get("data")) or []:
        if ev.get("matchStatus") not in ("not_started", None) or not ev.get("active", True):
            continue
        key = ev.get("betradarId") or ev.get("id")
        key = key if str(key).startswith("sr:match:") else None
        start = ms_to_dt(ev["scheduledTime"])
        url = f"https://www.bangbet.com/ng/sport/match/{ev.get('id')}"
        for g in ev.get("marketList") or []:
            for m in g.get("markets") or []:
                mk = BR_MARKETS.get(str(m.get("id")))
                if not mk or not m.get("active", True):
                    continue
                if mk == "1X2" and sport != "football":
                    continue
                line = ""
                if mk == "OU":
                    if str(m.get("specifiers") or "").rstrip("&") != f"total={OU_LINE}":
                        continue
                    line = OU_LINE
                for o in m.get("outcomes") or []:
                    oc = OUTCOMES[mk].get(str(o.get("id")))
                    if not oc or not o.get("active", True) or o.get("outcomeActive") is False:
                        continue
                    try:
                        odds = float(o["odds"])
                    except (TypeError, ValueError, KeyError):
                        continue
                    if odds > 1.0:
                        out.append(OddsRec("BangBet", key, sport, ev["homeTeamName"], ev["awayTeamName"], start, mk,
                                           line, oc, odds, url=url, currency="NGN",
                                           tournament=ev.get("tournamentName", "")))
    return out


class BangBet(Book):
    name = "BangBet"
    sports = tuple(SPORT_IDS)

    async def fetch(self, http, sports=None):
        recs = []
        for sport in sports or self.sports:
            if sport not in SPORT_IDS:
                continue
            first = await http.post(URL, body(sport, 1, 0))
            idx = group_indexes(sport, first) or [0]
            for gi in idx:
                for page in range(1, PAGES[sport] + 1):
                    data = first if (gi == 0 and page == 1) else await http.post(URL, body(sport, page, gi))
                    recs += parse(sport, data)
                    total = ((data.get("data") or {}).get("total")) or 0
                    if page * 100 >= total:
                        break
        return recs
