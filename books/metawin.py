"""MetaWin sportsbook (white-label by OneBitTech, Sportradar-traded). Public JSON API, no auth.
Odds use Betradar market/outcome ids and matches carry IdBR = "sr:match:<id>", so they join SportyBet/Stake
exactly. Start times come in the API server's zone (husoHorarioServidor -03:00). Stakes are crypto (USD)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

from books.base import BR_MARKETS, BR_OUTCOMES, OU_LINE, Book
from models import OddsRec

API = "https://api.metawin.onebittech.com/api/vaix/top-upcoming-matches"
SERVER_TZ = timezone(timedelta(hours=-3))
SPORT_CODE = {"football": "sr:sport:1", "mma": "sr:sport:117", "tennis": "sr:sport:5",
              "basketball": "sr:sport:2", "boxing": "sr:sport:10"}
COUNT = {"football": 120, "mma": 40, "tennis": 60, "basketball": 60, "boxing": 30}   # ~6 s per 150 football rows; client timeout 15 s


def match_url(id_partido, id_proveedor=20) -> str:
    return f"https://metawin.com/sports/matches/{id_proveedor}/{id_partido}"


def _start(s: str) -> datetime | None:
    try:
        return datetime.strptime(s, "%Y-%m-%d %H:%M:%S").replace(tzinfo=SERVER_TZ).astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


def parse(sport: str, rows: list) -> list[OddsRec]:
    out = []
    for p in rows or []:
        if p.get("EsOutright") == "S" or (p.get("SportEventStatus") or {}).get("Status") not in (None, "not_started"):
            continue
        comps = p.get("Competidores") or (p.get("Info") or {}).get("Competidores") or []
        start = _start(p.get("FechaPlanInicioPartido", ""))
        if len(comps) != 2 or not start:
            continue
        home, away = comps[0].get("Nombre", ""), comps[1].get("Nombre", "")
        br = p.get("IdBR") or ""
        key = br if br.startswith("sr:match:") else None
        url = match_url(p.get("IdPartido"), p.get("IdProveedor", 20))
        seen = set()
        for m in p.get("Modalidades") or []:
            mid = str(m.get("CodProveedorModalidad"))
            mk = BR_MARKETS.get(mid)
            if not mk or m.get("Estado") != "A":
                continue
            if mk in ("OU", "BTTS", "1X2") and sport != "football":
                continue
            for o in m.get("Ofertas") or []:
                if o.get("Estado") != "A":
                    continue
                line = ""
                if mk == "OU":
                    if o.get("Especificador") != f"{{total={OU_LINE}}}":
                        continue
                    line = OU_LINE
                elif o.get("Especificador") not in (None, "", "{}"):
                    continue
                oc = BR_OUTCOMES[mk].get(str(o.get("CodProveedorOferta")))
                try:
                    odds = float(o.get("CotizacionWeb") or o.get("CotizacionTicket") or 0)
                except (TypeError, ValueError):
                    continue
                if not oc or odds <= 1.0 or (mid, line, oc) in seen:
                    continue
                seen.add((mid, line, oc))
                out.append(OddsRec("MetaWin", key, sport, home, away, start, mk, line, oc, odds,
                                   url=url, currency="USD", tournament=p.get("InstanciaTorneo", "")))
    return out


class MetaWin(Book):
    name = "MetaWin"
    currency = "USD"

    async def fetch(self, http, sports=None):
        recs = []
        for sport in sports or self.sports:
            q = urlencode({"idProveedor": 20, "count": COUNT[sport], "groupLimit": COUNT[sport],
                           "sport": SPORT_CODE[sport], "sportType": "T"})
            rows = await http.get(f"{API}?{q}", headers={"Accept-Language": "en-GB"})
            recs += parse(sport, rows if isinstance(rows, list) else [])
        return recs
