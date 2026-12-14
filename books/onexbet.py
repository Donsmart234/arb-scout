"""1xBet LineFeed JSON. Blocked from US IPs (redirect to /en/block); tried at runtime, reported in /books.
No challenge solving: any redirect/403 marks the book blocked for this scan.
Field layout (public LineFeed): Value[] of games {I id, O1 home, O2 away, S start unix, L league, LI league id,
E [{G group, T type, C odds, P line}]}; G1: T1 home, T2 draw, T3 away; G17: T9 over, T10 under (P = line)."""
from __future__ import annotations

from datetime import datetime, timezone

from books.base import OU_LINE, Book, slug_us
from models import OddsRec
from net import Blocked

HOSTS = ("https://1xbet.ng", "https://1xbet.com")
PATHS = ("/service-api/LineFeed/Get1x2_VZip", "/LineFeed/Get1x2_VZip")
SPORT_IDS = {"football": 1, "basketball": 3, "tennis": 4, "boxing": 9, "mma": 56}
URL_SPORT = {"football": "football", "basketball": "basketball", "tennis": "tennis", "boxing": "boxing", "mma": "mma"}


def parse(sport: str, payload: dict, host: str = HOSTS[0], book: str = "1xBet") -> list[OddsRec]:
    out = []
    for g in payload.get("Value") or []:
        if not g.get("O1") or not g.get("O2") or not g.get("S"):
            continue
        start = datetime.fromtimestamp(int(g["S"]), tz=timezone.utc)
        url = (f"{host}/en/line/{URL_SPORT[sport]}/{g.get('LI', '')}-{slug_us(g.get('L', '')).lower()}/"
               f"{g['I']}-{slug_us(g['O1']).lower()}-{slug_us(g['O2']).lower()}")
        evs = g.get("E") or []
        has_draw = any(e.get("G") == 1 and e.get("T") == 2 for e in evs)
        for e in evs:
            grp, t, c = e.get("G"), e.get("T"), e.get("C")
            if not c or c <= 1.0:
                continue
            if grp == 1:
                if sport == "football":
                    mk = "1X2"
                else:
                    mk = "WIN3" if has_draw else "WIN2"
                oc = {1: "1", 2: "X", 3: "2"}.get(t)
                if oc == "X" and mk == "WIN2":
                    continue
                line = ""
            elif grp == 17 and sport == "football" and str(e.get("P")) == OU_LINE:
                mk, oc, line = "OU", {9: "O", 10: "U"}.get(t), OU_LINE
            else:
                continue
            if oc:
                out.append(OddsRec(book, None, sport, g["O1"], g["O2"], start, mk, line, oc, float(c),
                                   url=url, currency="NGN", tournament=g.get("L", "")))
    return out


class OneXBet(Book):
    name = "1xBet"

    async def fetch(self, http, sports=None):
        errs = []
        for host in HOSTS:
            for path in PATHS:
                recs = []
                try:
                    for sport in sports or self.sports:
                        data = await http.get(f"{host}{path}?sports={SPORT_IDS[sport]}&count=50&lng=en"
                                              f"&mode=4&country=132&getEmpty=true")
                        recs += parse(sport, data, host)
                    return recs
                except Exception as e:  # noqa: BLE001  try the next mirror / path, then give up
                    errs.append(f"{host[8:]}{path.split('/Get')[0]}: {str(e)[:60]}")
        raise Blocked(" | ".join(errs)[:300])
