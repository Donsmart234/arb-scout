"""Auto-settle recorded bets from ESPN's public scoreboards (no key needed).

Covers football (every league ESPN lists), UFC, NBA and ATP/WTA tour tennis (match winner only). Anything it cannot find stays open for a manual tap.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

import aiohttp

from matching import name_sim

log = logging.getLogger("results")
BASE = "https://site.api.espn.com/apis/site/v2/sports/"
PATHS = {"football": ["soccer/all"], "mma": ["mma/ufc"], "basketball": ["basketball/nba"],
         "tennis": ["tennis/atp", "tennis/wta"]}
DONE_AFTER = {"football": 2.25, "mma": 6.0, "basketball": 3.0, "tennis": 3.0}   # hours after start before we look
MATCH = 0.82


def _ts(s):
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None


def parse(sport: str, data: dict) -> list[dict]:
    """Flatten a scoreboard into finished matches: home, away, scores, winner side, start."""
    out = []
    for ev in data.get("events") or []:
        comps = list(ev.get("competitions") or [])
        for g in ev.get("groupings") or []:      # tennis: one event per tournament, matches inside groupings
            comps += g.get("competitions") or []
        for c in comps:
            st = (c.get("status") or ev.get("status") or {}).get("type") or {}
            if not st.get("completed"):
                continue
            comp = c.get("competitors") or []
            if len(comp) != 2:
                continue
            side = {}
            for i, x in enumerate(comp):
                who = x.get("team") or x.get("athlete") or {}
                key = x.get("homeAway") or ("home" if i == 0 else "away")
                try:
                    score = int(float(x["score"])) if x.get("score") not in (None, "") else None
                except (ValueError, TypeError):
                    score = None
                side[key] = {"name": who.get("displayName") or who.get("name") or "",
                             "alt": who.get("shortDisplayName") or "", "score": score, "winner": bool(x.get("winner"))}
            if "home" not in side or "away" not in side:
                continue
            h, a = side["home"], side["away"]
            out.append({"home": h["name"], "away": a["name"], "home_alt": h["alt"], "away_alt": a["alt"],
                        "hs": h["score"], "as": a["score"], "start": _ts(c.get("date") or ev.get("date")),
                        "winner": "home" if h["winner"] else "away" if a["winner"] else None,
                        "detail": st.get("name", "")})
    return out


def _sim(a: str, r: dict, k: str) -> float:
    return max(name_sim(a, r[k]), name_sim(a, r.get(k + "_alt") or ""))


def find(bet: dict, results: list[dict]) -> tuple[dict, bool] | None:
    """Return (result, swapped) for the bet's event, or None."""
    start = _ts(bet.get("start"))
    best = None
    for r in results:
        if start and r["start"] and abs((r["start"] - start).total_seconds()) > 3 * 3600:
            continue
        same = min(_sim(bet["home"], r, "home"), _sim(bet["away"], r, "away"))
        swap = min(_sim(bet["home"], r, "away"), _sim(bet["away"], r, "home"))
        sc, sw = (same, False) if same >= swap else (swap, True)
        if sc >= MATCH and (best is None or sc > best[0]):
            best = (sc, r, sw)
    return (best[1], best[2]) if best else None


def leg_result(leg: dict, r: dict, swapped: bool):
    """True if the leg won, False if lost, 'void' for a push, None if it can't be judged."""
    hs, as_ = (r["as"], r["hs"]) if swapped else (r["hs"], r["as"])
    winner = r["winner"]
    if winner and swapped:
        winner = "away" if winner == "home" else "home"
    m, o = leg.get("market"), leg.get("outcome")
    if m in ("1X2", "WIN2", "WIN3"):
        if hs is not None and as_ is not None and m != "WIN2":
            res = "1" if hs > as_ else "2" if as_ > hs else "X"
        elif winner:
            res = "1" if winner == "home" else "2"
        elif hs is not None and as_ is not None and hs == as_:
            res = "X"
        else:
            return None
        if m == "WIN2" and res == "X":
            return "void"
        return o == res
    if hs is None or as_ is None:
        return None
    if m == "OU":
        try:
            line = float(leg.get("line"))
        except (ValueError, TypeError):
            return None
        tot = hs + as_
        if tot == line:
            return "void"
        return (tot > line) == (o == "O")
    if m == "BTTS":
        return (hs > 0 and as_ > 0) == (o == "Y")
    return None


def outcome(bet: dict, r: dict, swapped: bool):
    """Index of the winning leg, 'void', or None when unclear."""
    res = [leg_result(lg, r, swapped) for lg in bet["legs"]]
    if any(x is None for x in res):
        return None
    if all(x == "void" for x in res):
        return "void"
    wins = [i for i, x in enumerate(res) if x is True]
    return wins[0] if len(wins) == 1 else None


def due(bet: dict, now: datetime) -> bool:
    start = _ts(bet.get("start"))
    if bet.get("status") != "open" or not start or bet.get("sport") not in PATHS or not bet.get("home"):
        return False
    return now >= start + timedelta(hours=DONE_AFTER[bet["sport"]]) and now <= start + timedelta(days=4)


async def _get(s: aiohttp.ClientSession, url: str) -> dict:
    try:
        async with s.get(url, timeout=aiohttp.ClientTimeout(total=12)) as r:
            return await r.json(content_type=None) if r.status == 200 else {}
    except Exception as e:  # noqa: BLE001
        log.warning("espn %s: %s", url, type(e).__name__)
        return {}


async def fetch(pairs: set[tuple[str, str]]) -> dict[str, list[dict]]:
    """pairs: (sport, YYYYMMDD). Returns results per sport."""
    out: dict[str, list[dict]] = {}
    async with aiohttp.ClientSession(headers={"User-Agent": "Mozilla/5.0"}) as s:
        jobs = [(sp, p, d) for sp, d in pairs for p in PATHS[sp]]
        datas = await asyncio.gather(*[_get(s, f"{BASE}{p}/scoreboard?dates={d}&limit=1000") for sp, p, d in jobs])
        for (sp, _, _), data in zip(jobs, datas):
            out.setdefault(sp, []).extend(parse(sp, data))
    return out


async def settle_open(bets: list[dict], settle, now: datetime | None = None) -> int:
    """Settle every due bet it can; `settle(bet, result)` applies the result. Returns how many changed."""
    now = now or datetime.now(timezone.utc)
    todo = [b for b in bets if due(b, now)]
    if not todo:
        return 0
    pairs = set()
    for b in todo:
        st = _ts(b["start"])
        for k in (-1, 0, 1):
            pairs.add((b["sport"], (st + timedelta(days=k)).strftime("%Y%m%d")))
    res = await fetch(pairs)
    n = 0
    for b in todo:
        hit = find(b, res.get(b["sport"], []))
        if not hit:
            continue
        o = outcome(b, *hit)
        if o is None:
            continue
        settle(b, o)
        b["auto"] = True
        r, sw = hit
        if r["hs"] is None or r["as"] is None:
            b["score"] = ""
        else:
            b["score"] = f"{r['as']}-{r['hs']}" if sw else f"{r['hs']}-{r['as']}"
        n += 1
    return n
