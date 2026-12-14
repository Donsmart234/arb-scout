"""BetKing NG (Betagy platform) public feed at sportsapicdn-desktop.betking.com. Nigeria only: from other networks
it answers a Cloudflare challenge, so it is read through the user's phone relay (no challenge solving here).
Feeds: mostpopularsports/en/1/7/<n>/ and per-tournament en/4/<id>/0/0 (ids carry the 20000000 prefix); both are
AreaMatches[].Items[] with OddsCollection[] (OddsType.OddsTypeName "1X2", "Total Goals 2.5" / "Over/Under (2.5)"
with SpecialBetValue 2.5, "GG/NG"; MatchOdds[].OddAttribute.OddName + Outcome.OddOutcome). Football only.
Schema checked against an archived 2025 response (tests/fixtures/betking_popular_2025.json). ExtProvIDItem is not
treated as a Betradar id; events join by names + start time."""
from __future__ import annotations

from books.base import OU_LINE, Book
from books.nairabet import parse_start
from models import OddsRec

API = "https://sportsapicdn-desktop.betking.com/api/feeds/prematch/"
POPULAR = API + "mostpopularsports/en/1/7/50/"
LEAGUES = (20000841, 20000863, 20001007, 20001108, 20001104, 20003775, 20000909, 20001025, 20001179, 20000939)
LEAGUE_URL = API + "en/4/{lid}/0/0"
OC_1X2 = {"1": "1", "x": "X", "2": "2"}
OC_OU = {"over": "O", "ov.": "O", "ov": "O", "under": "U", "un.": "U", "un": "U"}
OC_BTTS = {"gg": "Y", "yes": "Y", "ng": "N", "no": "N"}


def _start(s):
    """BetKing ItemDate is ISO; with no zone it is treated as UTC (one parser for all books: nairabet.parse_start)."""
    return parse_start(s)


def _items(payload):
    blocks = payload if isinstance(payload, list) else [payload]
    for b in blocks:
        for am in (b or {}).get("AreaMatches") or []:
            if am.get("SportID") not in (1, None):
                continue
            for it in am.get("Items") or []:
                yield it


def _market(oc: dict):
    name = str((oc.get("OddsType") or {}).get("OddsTypeName") or "").strip().lower()
    sv = float(oc.get("SpecialBetValue") or 0)
    if name == "1x2":
        return "1X2", "", OC_1X2
    if (name.startswith("total goals") or name.startswith("over/under")) and abs(sv - float(OU_LINE)) < 1e-9 \
            and "half" not in name and "team" not in name:
        return "OU", OU_LINE, OC_OU
    if name in ("gg/ng", "both teams to score"):
        return "BTTS", "", OC_BTTS
    return None, "", None


def parse(payload) -> list[OddsRec]:
    out = []
    for it in _items(payload):
        nm = str(it.get("ItemName") or "")
        if " - " not in nm or it.get("IsAntepost"):
            continue
        home, away = [x.strip() for x in nm.split(" - ", 1)]
        start = _start(it.get("ItemDate"))
        if not start:
            continue
        for oc in it.get("OddsCollection") or []:
            mk, line, table = _market(oc)
            if not mk:
                continue
            for mo in oc.get("MatchOdds") or []:
                o = table.get(str((mo.get("OddAttribute") or {}).get("OddName") or "").strip().lower())
                try:
                    price = float((mo.get("Outcome") or {}).get("OddOutcome"))
                except (TypeError, ValueError):
                    continue
                if o and price > 1.0:
                    out.append(OddsRec("BetKing", None, "football", home, away, start, mk, line, o, price,
                                       url="https://www.betking.com/sports/s/prematch", currency="NGN",
                                       tournament=str(it.get("TournamentName") or "")))
    return out


class BetKing(Book):
    name = "BetKing"
    sports = ("football",)

    async def fetch(self, http, sports=None):
        if sports and "football" not in sports:
            return []
        recs = parse(await http.get(POPULAR))
        for lid in LEAGUES:
            try:
                recs += parse(await http.get(LEAGUE_URL.format(lid=lid)))
            except Exception:  # noqa: BLE001  one league failing doesn't sink the book
                continue
        seen, out = set(), []
        for r in recs:
            k = (r.home, r.away, r.market, r.line, r.outcome)
            if k not in seen:
                seen.add(k)
                out.append(r)
        return out
