"""Read bet-slip screenshots with Gemini vision and turn them into a Recap bet."""
from __future__ import annotations

import hashlib
import json
import os
import time
from datetime import datetime, timezone

import aiohttp

MODEL = os.environ.get("GEMINI_MODEL", "gemini-flash-latest")
URL = "https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent"
PROMPT = """You read sports betting slip screenshots (SportyBet, Stake, Bet9ja, 1xBet, MSport, Betway, MetaWin...).
Each image is one slip. Return JSON only: {"slips": [ ... one object per single bet you can see ... ]}.
Each object: {"book": bookmaker name, "home": first team/player as listed, "away": second team/player,
"sport": "football"|"mma"|"basketball"|"tennis"|"boxing"|"other", "market": market name as shown,
"pick": the selection in plain words (team/player name, "Draw", "Over 2.5"...), "odds": final odds as a number
(the boosted price if a boost is shown), "orig_odds": crossed-out price or null, "stake": number,
"currency": "NGN" for naira or "USDT"/"USD"/"BTC" etc, "status": "won"|"lost"|"void"|"open"|"cashout",
"returned": amount actually paid out as a number (0 if lost, null if open), "start": match date-time as shown or null,
"score": final score as shown or null}.
Never guess a number you cannot read; use null. Ignore promo banners and balances."""


def key() -> str:
    return os.environ.get("GEMINI_API_KEY", "").strip()


async def read(images: list[tuple[str, str]]) -> list[dict]:
    """images: (mime, base64). Returns slip dicts."""
    if not key():
        raise RuntimeError("slip reading is not set up yet (no GEMINI_API_KEY)")
    parts = [{"text": PROMPT}] + [{"inline_data": {"mime_type": m, "data": d}} for m, d in images]
    body = {"contents": [{"parts": parts}],
            "generationConfig": {"temperature": 0, "response_mime_type": "application/json"}}
    async with aiohttp.ClientSession() as s:
        async with s.post(URL.format(m=MODEL), json=body, headers={"x-goog-api-key": key()},
                          timeout=aiohttp.ClientTimeout(total=60)) as r:
            j = await r.json(content_type=None)
            if r.status != 200:
                raise RuntimeError(f"reader error {r.status}: {str(j)[:120]}")
    txt = "".join(p.get("text", "") for p in j["candidates"][0]["content"]["parts"])
    txt = txt.strip().removeprefix("```json").removeprefix("```").removesuffix("```")
    data = json.loads(txt)
    return [x for x in (data.get("slips") if isinstance(data, dict) else data) or [] if isinstance(x, dict)]


def _num(v):
    try:
        return float(str(v).replace(",", "").replace("₦", "").strip())
    except (ValueError, TypeError):
        return None


def build_bet(slips: list[dict], usd_ngn: float, now: float | None = None) -> dict:
    """Combine the slips of one event (one per side) into a Recap bet. Uses the actual payouts on the slips."""
    now = now or time.time()
    legs, total, returned, any_open = [], 0.0, 0.0, False
    for s in slips:
        stake, odds = _num(s.get("stake")), _num(s.get("odds"))
        if not stake or not odds:
            raise ValueError("could not read the stake or odds on a slip")
        cur = (s.get("currency") or "NGN").upper()
        rate = 1.0 if cur in ("NGN", "₦") else usd_ngn if cur in ("USD", "USDT", "USDC", "$") else None
        if rate is None:
            raise ValueError(f"can't convert {cur} yet")
        st = (s.get("status") or "open").lower()
        ret = _num(s.get("returned"))
        if st == "lost":
            ret = 0.0
        elif st == "void":
            ret = stake if ret is None else ret
        elif st in ("won", "cashout") and ret is None:
            ret = stake * odds
        any_open |= st == "open" or ret is None
        sn = round(stake * rate)
        total += sn
        returned += round((ret or 0) * rate)
        legs.append({"book": s.get("book") or "Book", "pick": s.get("pick") or "", "odds": odds,
                     "orig_odds": _num(s.get("orig_odds")), "currency": cur, "stake": stake, "stake_ngn": sn,
                     "payout_ngn": round(stake * odds * rate), "boosted": bool(s.get("orig_odds")),
                     "market": s.get("market") or "", "status": st,
                     "returned_ngn": None if ret is None else round(ret * rate)})
    first = slips[0]
    title = f"{first.get('home') or ''} vs {first.get('away') or ''}".strip(" vs") or legs[0]["pick"]
    worst = round(min(lg["payout_ngn"] for lg in legs) - total)
    best = round(max(lg["payout_ngn"] for lg in legs) - total)
    bet = {"id": hashlib.sha1(f"{title}|{now}".encode()).hexdigest()[:10],
           "at": datetime.fromtimestamp(now, timezone.utc).isoformat(), "title": title,
           "sport": first.get("sport") or "", "tournament": "", "start": None,
           "home": first.get("home") or "", "away": first.get("away") or "", "legs": legs,
           "total_ngn": round(total), "worst": worst, "best": best, "from_slips": True, "manual": True,
           "score": first.get("score") or ""}
    if any_open:
        bet.update(status="open", won=None, profit=None)
    else:
        wins = [i for i, lg in enumerate(legs) if lg["status"] in ("won", "cashout")]
        profit = round(returned - total)
        if wins:
            bet.update(status="settled", won=wins[0], profit=profit)
        else:
            bet.update(status="void" if all(lg["status"] == "void" for lg in legs) else "settled",
                       won=None, profit=profit)
    return bet


def group(slips: list[dict]) -> list[list[dict]]:
    """Split slips into events: slips whose two names match (either order) belong together."""
    from matching import name_sim

    def same(a, b):
        ah, aa, bh, ba = (a.get("home") or ""), (a.get("away") or ""), (b.get("home") or ""), (b.get("away") or "")
        return max(min(name_sim(ah, bh), name_sim(aa, ba)), min(name_sim(ah, ba), name_sim(aa, bh))) >= 0.8
    out: list[list[dict]] = []
    for s in slips:
        for g in out:
            if same(g[0], s):
                g.append(s)
                break
        else:
            out.append([s])
    return out


def build_bets(slips: list[dict], usd_ngn: float, now: float | None = None) -> list[dict]:
    now = now or time.time()
    return [build_bet(g, usd_ngn, now + i / 1000) for i, g in enumerate(group(slips))]
