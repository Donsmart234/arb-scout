"""Stake.com sportsbook via its public GraphQL (no auth). Prices in decimal, stakes in USD.

Enhanced prices: Stake exposes `fixture.incentives { type market }` (type ENHANCED_PRICE, market = Betradar
market id) but NOT which outcome is boosted nor the boosted price. On 2026-12-12 every boosted price equalled
1.5 x the normal price (Pereira 2.48->3.72, Pavlovich 1.57->2.35, Oliveira 1.66->2.49, Lopes 2.29->3.44),
so the boosted price is ESTIMATED as floor(normal x STAKE_BOOST_FACTOR, 2 dp). When fewer incentives than
outcomes exist we cannot tell which side is boosted, so each outcome becomes a 'possible boost' leg and the
alert says to confirm on the Stake slip.

Checked 2026-12-14: the public GraphQL Incentive type has only id, type, market, startDate, endDate, name (no outcome,
price, % or cap; introspection is off). Stake's promotions pages (e.g. "UEFA Champions League (+50% boost)" lists)
sit behind a Cloudflare challenge from datacenter IPs and load from a CMS with no public dataset, so they are not
read. Boost legs pair with other books through the normal strict event match; caps come from config by sport."""
from __future__ import annotations

import math
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import config
from books.base import BR_MARKETS, BR_OUTCOMES, OU_LINE, Book
from models import OddsRec

URL = "https://stake.com/_api/graphql"
SPORT_SLUG = {"football": "soccer", "mma": "mma", "tennis": "tennis", "basketball": "basketball", "boxing": "boxing"}
QUERY = """query ArbScout($sport: String!, $tl: Int!, $fl: Int!) {
  slugSport(sport: $sport) {
    tournamentList(type: upcoming, limit: $tl) {
      name slug category { slug }
      fixtureList(type: upcoming, limit: $fl) {
        slug extId status
        data { ... on SportFixtureDataMatch { startTime competitors { name extId } } }
        incentives { type market startDate endDate }
        groups(groups: ["main", "winner"], status: [active]) {
          templates(limit: 8, includeEmpty: false) {
            markets { extId specifiers status outcomes { name odds active extId } }
          }
        }
      }
    }
  }
}"""
LIMITS = {"football": (60, 12), "mma": (25, 20), "tennis": (30, 10), "basketball": (25, 10), "boxing": (15, 10)}


def boosted_price(odds: float, factor: float) -> float:
    return math.floor(odds * factor * 100 + 1e-6) / 100


def _dt(s: str) -> datetime:
    d = parsedate_to_datetime(s)
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def parse(sport: str, payload: dict, factor: float | None = None, max_usd: float | None = None,
          now: datetime | None = None) -> list[OddsRec]:
    factor = factor or config.STAKE_BOOST_FACTORS.get(sport, config.STAKE_BOOST_FACTOR)
    max_usd = max_usd or config.STAKE_BOOST_MAX_BY_SPORT.get(sport, config.STAKE_BOOST_MAX_USD)
    now = now or datetime.now(timezone.utc)
    if payload.get("errors") and not ((payload.get("data") or {}).get("slugSport") or {}).get("tournamentList"):
        raise RuntimeError(str(payload["errors"])[:200])   # partial errors (one fixture rate-limited) are skipped
    out = []
    sp = ((payload.get("data") or {}).get("slugSport") or {})
    for t in sp.get("tournamentList") or []:
        for f in t.get("fixtureList") or []:
            if f.get("status") != "active":
                continue
            d = f.get("data") or {}
            comps = d.get("competitors") or []
            if len(comps) != 2 or not d.get("startTime"):
                continue
            start = _dt(d["startTime"])
            home, away = comps[0]["name"], comps[1]["name"]
            ext = f.get("extId") or ""
            key = ext if ext.startswith("sr:match:") else None
            url = f"https://stake.com/sports/{SPORT_SLUG[sport]}/{t['category']['slug']}/{t['slug']}/{f['slug']}"
            inc = {}
            for i in f.get("incentives") or []:
                if i.get("type") != "ENHANCED_PRICE":
                    continue
                try:
                    if i.get("endDate") and _dt(i["endDate"]) < now:
                        continue
                except (TypeError, ValueError):
                    pass
                inc[str(i.get("market"))] = inc.get(str(i.get("market")), 0) + 1
            seen = set()
            for g in f.get("groups") or []:
                for tp in g.get("templates") or []:
                    for m in tp.get("markets") or []:
                        mid = str(m.get("extId"))
                        mk = BR_MARKETS.get(mid)
                        if not mk or m.get("status") != "active":
                            continue
                        line = ""
                        if mk in ("OU", "BTTS", "1X2") and sport != "football":
                            continue   # e.g. MMA rounds totals: not comparable
                        if mk == "OU":
                            if m.get("specifiers") != f"total={OU_LINE}":
                                continue
                            line = OU_LINE
                        elif m.get("specifiers"):
                            continue
                        if (mid, line) in seen:
                            continue
                        seen.add((mid, line))
                        outs = [o for o in m.get("outcomes") or [] if o.get("active")]
                        n_inc = inc.get(mid, 0)
                        certain = n_inc >= len(outs) > 0
                        for o in outs:
                            oc = BR_OUTCOMES[mk].get(str(o.get("extId")))
                            if not oc or not o.get("odds") or float(o["odds"]) <= 1.0:
                                continue
                            odds = float(o["odds"])
                            base = OddsRec("Stake", key, sport, home, away, start, mk, line, oc, odds,
                                           url=url, currency="USD", tournament=t.get("name", ""))
                            out.append(base)
                            if n_inc:
                                note = ("boosted price estimated at %.1fx; confirm on the Stake slip" % factor
                                        if certain else
                                        "Stake shows a boost on this market but not which side; "
                                        "confirm this side is boosted on the slip")
                                out.append(OddsRec("Stake", key, sport, home, away, start, mk, line, oc,
                                                   boosted_price(odds, factor), boosted=True,
                                                   boost_max_stake=max_usd, url=url, currency="USD",
                                                   orig_odds=odds, note=note, tournament=t.get("name", "")))
    return out


class Stake(Book):
    name = "Stake"
    currency = "USD"

    async def fetch(self, http, sports=None):
        recs = []
        for sport in sports or self.sports:
            tl, fl = LIMITS[sport]
            data = await http.post(URL, {"query": QUERY, "variables": {"sport": SPORT_SLUG[sport], "tl": tl, "fl": fl}},
                                   headers={"x-language": "en", "content-type": "application/json"})
            recs += parse(sport, data)
        return recs
