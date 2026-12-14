"""Owner-only network diagnostics (GET /diag?token=SCAN_TOKEN). Probes each source from wherever the server runs
and reports status code, a few response headers and the first 200 chars of the body. Read-only; no challenge
solving, no proxies. `?only=stake,sporty` filters probes by name substring."""
from __future__ import annotations

import asyncio
import json
import time

import aiohttp

import config

BROWSER = {
    "User-Agent": config.UA,
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-GB,en-US;q=0.9,en;q=0.8",
    "Accept-Encoding": "gzip, deflate",
    "sec-ch-ua": '"Google Chrome";v="131", "Chromium";v="131", "Not_A Brand";v="24"',
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": '"Windows"',
    "Sec-Fetch-Dest": "empty",
    "Sec-Fetch-Mode": "cors",
    "Sec-Fetch-Site": "same-origin",
}
SPORTY_Q = ("/api/ng/factsCenter/pcUpcomingEvents?sportId=sr%3Asport%3A117&marketId=186&pageSize=5&pageNum=1"
            "&option=1")
STAKE_Q = {"query": "query D { slugSport(sport: \"mma\") { name } }"}
STAKE_HOSTS = ("stake.com", "stake.bet", "stake.ac", "stake.games", "stake.ceo", "stake.pet", "stake.mba",
               "stake.jp", "stake.bz", "stake.us")


def _sporty(name, host, warm=False, extra=None):
    h = dict(BROWSER, Referer=f"https://{host}/ng/", Origin=f"https://{host}", clientid="web",
             operid="2", platform="web")
    h.update(extra or {})
    return dict(name=name, method="GET", url=f"https://{host}{SPORTY_Q}", headers=h,
                warm=f"https://{host}/ng/" if warm else None)


def _stake(host, browser=True):
    h = {"content-type": "application/json", "x-language": "en"}
    if browser:
        h = dict(BROWSER, **h, Origin=f"https://{host}", Referer=f"https://{host}/sports/home")
    return dict(name=f"stake {host}" + ("" if browser else " plain"), method="POST",
                url=f"https://{host}/_api/graphql", headers=h, body=STAKE_Q)


PROBES = (
    [dict(name="sportybet plain", method="GET", url="https://www.sportybet.com" + SPORTY_Q, headers={}),
     _sporty("sportybet browser", "www.sportybet.com"),
     _sporty("sportybet browser+warm", "www.sportybet.com", warm=True),
     _sporty("sportybet bare host", "sportybet.com"),
     dict(name="sportybet home", method="GET", url="https://www.sportybet.com/ng/",
          headers=dict(BROWSER, Accept="text/html,application/xhtml+xml,*/*;q=0.8", **{"Sec-Fetch-Mode": "navigate",
                                                                                      "Sec-Fetch-Dest": "document"}))]
    + [_stake("stake.com", browser=False)] + [_stake(h) for h in STAKE_HOSTS]
    + [dict(name="binance api price", method="GET", url="https://api.binance.com/api/v3/ticker/price?symbol=BTCUSDT"),
       dict(name="binance vision bookTicker", method="GET",
            url="https://data-api.binance.vision/api/v3/ticker/bookTicker?symbol=BTCUSDT"),
       dict(name="binance vision 24hr", method="GET",
            url="https://data-api.binance.vision/api/v3/ticker/24hr?symbol=BTCUSDT"),
       dict(name="binance api-gcp", method="GET", url="https://api-gcp.binance.com/api/v3/ticker/price?symbol=BTCUSDT"),
       dict(name="bybit p2p", method="POST", url="https://api2.bybit.com/fiat/otc/item/online",
            headers=dict(BROWSER, Origin="https://www.bybit.com", Referer="https://www.bybit.com/"),
            body={"tokenId": "USDT", "currencyId": "NGN", "side": "1", "size": "5", "page": "1", "amount": ""}),
       dict(name="binance p2p", method="POST", url="https://p2p.binance.com/bapi/c2c/v2/friendly/c2c/adv/search",
            body={"asset": "USDT", "fiat": "NGN", "tradeType": "BUY", "page": 1, "rows": 5}),
       dict(name="1xbet ng", method="GET", url="https://1xbet.ng/LineFeed/GetSportsShortZip?sports=1&lng=en"),
       dict(name="bet9ja", method="GET",
            url="https://sports.bet9ja.com/desktop/feapi/PalimpsestAjax/GetEventsInDailyBundleV3?DISP=0"
                "&v_cache_version=1"),
       dict(name="betking popular", method="GET",
            url="https://sportsapicdn-desktop.betking.com/api/feeds/prematch/mostpopularsports/en/1/7/5/",
            headers=dict(BROWSER, Origin="https://www.betking.com", Referer="https://www.betking.com/")),
       dict(name="nairabet altenar", method="GET",
            url="https://sb2frontend-altenar2.biahosted.com/api/widget/GetEvents?culture=en-GB&timezoneOffset=-60"
                "&integration=nairabet&deviceType=1&numFormat=en-GB&countryCode=NG&eventCount=0&sportId=66",
            headers=dict(BROWSER, Origin="https://nairabet.com", Referer="https://nairabet.com/")),
       dict(name="bangbet match list", method="POST", url="https://bet-api.bangbet.com/api/bet/match/list",
            headers=dict(BROWSER, Origin="https://www.bangbet.com", Referer="https://www.bangbet.com/"),
            body={"sportId": "sr:sport:1", "producer": 3, "position": 17, "page": 1, "pageSize": 5, "timeZone": "+1",
                  "dataGroup": False, "sortType": 2, "country": "ng", "showMarket": True, "highLight": False,
                  "groupIndex": 0}),
       dict(name="22bet com", method="GET",
            url="https://22bet.com/service-api/LineFeed/Get1x2_VZip?sports=1&count=5&lng=en&mode=4&country=132"),
       dict(name="22bet ng", method="GET",
            url="https://22bet.ng/service-api/LineFeed/Get1x2_VZip?sports=1&count=5&lng=en&mode=4&country=132"),
       dict(name="melbet com", method="GET",
            url="https://melbet.com/service-api/LineFeed/Get1x2_VZip?sports=1&count=5&lng=en&mode=4&country=132"),
       dict(name="melbet ng", method="GET",
            url="https://melbet.ng/service-api/LineFeed/Get1x2_VZip?sports=1&count=5&lng=en&mode=4&country=132"),
       dict(name="parimatch ng", method="GET", url="https://parimatch.ng/",
            headers=dict(BROWSER, Accept="text/html,*/*;q=0.8")),
       dict(name="egress ip", method="GET", url="https://api.ipify.org?format=json")]
)

KEEP_HEADERS = ("server", "cf-ray", "content-type", "location", "set-cookie", "x-cache", "via")


async def probe(s: aiohttp.ClientSession, p: dict) -> dict:
    t0 = time.time()
    out = {"name": p["name"], "url": p["url"]}
    try:
        if p.get("warm"):
            async with s.get(p["warm"], headers=dict(BROWSER, Accept="text/html,*/*;q=0.8"),
                             allow_redirects=True) as w:
                out["warm_status"] = w.status
                out["warm_cookies"] = sorted(c.key for c in s.cookie_jar)
        kw = dict(headers=p.get("headers") or {"User-Agent": config.UA}, allow_redirects=False)
        if p.get("body") is not None:
            kw["data"] = json.dumps(p["body"])
            kw["headers"] = dict(kw["headers"], **{"content-type": "application/json"})
        async with s.request(p["method"], p["url"], **kw) as r:
            body = await r.text(errors="replace")
            out["status"] = r.status
            out["headers"] = {k: (r.headers.get(k) or "")[:120] for k in KEEP_HEADERS if r.headers.get(k)}
            out["body"] = body[:200]
    except Exception as e:  # noqa: BLE001
        out["error"] = f"{type(e).__name__}: {str(e)[:120]}"
    out["ms"] = int((time.time() - t0) * 1000)
    return out


async def run(only: str = "") -> list[dict]:
    keys = [k.strip().lower() for k in only.split(",") if k.strip()]
    sel = [p for p in PROBES if not keys or any(k in p["name"].lower() for k in keys)]
    sem = asyncio.Semaphore(4)

    async def one(p):
        async with sem:   # fresh session per probe so cookies/warm-ups do not leak between hosts
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as s:
                return await probe(s, p)

    return await asyncio.gather(*(one(p) for p in sel))
