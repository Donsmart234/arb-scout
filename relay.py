"""Relay for sources that block the Render server's IP (geo / WAF / shared-IP bans).

A GitHub Actions runner runs scripts/remote_fetch.py, which records the raw public JSON responses of those sources
and POSTs them to /ingest. The server keeps them (memory + Supabase when configured) and, when its own fetch is
blocked, replays them through the normal parsers. No proxies, no challenge solving: the runner simply makes the
same public requests from a network the source accepts."""
from __future__ import annotations

import gzip
import json
import logging
import time

from net import Blocked, Http

log = logging.getLogger("relay")
# The first four keep their order (stale() default). Bet9ja, 1xBet and BetKing only answer a Nigerian connection
# (phone relay); the others can fall back on relayed copies when Render's own fetch is refused.
SOURCES = ("Stake", "SportyBet", "Binance", "Bybit P2P", "Bet9ja", "1xBet", "BetKing", "BangBet", "Nairabet",
           "22Bet", "Melbet")
MAX_AGE_S = 60 * 60            # crypto rates: an hour at most
ODDS_SOURCES = ("Stake", "SportyBet", "Bet9ja", "1xBet", "BetKing", "BangBet", "Nairabet", "22Bet", "Melbet")
PHONE_ONLY = ("Bet9ja", "1xBet", "BetKing", "Nairabet")   # Render can't read them (geo/WAF): phone relay
# Nairabet's Altenar feed answers Render's IP with a Cloudflare 403 (2026-12-14); it is not Nigeria-only.
ODDS_MAX_AGE_S = 20 * 60       # bookie odds move fast: older copies give false arbs, so never use them
STALE_S = 30 * 60              # older than this: on-demand /scan may ask GitHub for a fresh run
VOLATILE_KEYS = ("amount", "transAmount")   # bankroll-dependent filters the server applies itself


def call_key(method: str, url: str, body=None) -> str:
    if isinstance(body, dict):
        body = {k: v for k, v in body.items() if k not in VOLATILE_KEYS}
    return f"{method.upper()} {url} {json.dumps(body, sort_keys=True, separators=(',', ':'))}"


def age_text(sec: float) -> str:
    m = int(sec // 60)
    if m < 1:
        return "just now"
    if m < 90:
        return f"{m} min old"
    return f"{m // 60} h {m % 60:02d} min old"


class RecordingHttp(Http):
    """Http that remembers every successful response (used on the GitHub runner)."""

    def __init__(self, *a, trim=None, **kw):
        super().__init__(*a, **kw)
        self.calls: list[dict] = []
        self.trim = trim

    async def request(self, method, url, *, headers=None, json_body=None, allow_redirects=False):
        data = await super().request(method, url, headers=headers, json_body=json_body,
                                     allow_redirects=allow_redirects)
        rec = self.trim(url, data) if self.trim else data
        self.calls.append({"k": call_key(method, url, json_body), "r": rec})
        return data


class ReplayHttp:
    """Drop-in for Http that answers from recorded responses."""
    replay = True

    def __init__(self, calls: list[dict]):
        self.map = {c["k"]: c["r"] for c in calls}
        self.used = 0
        self.budget = 10_000

    async def request(self, method, url, *, headers=None, json_body=None, allow_redirects=False):
        k = call_key(method, url, json_body)
        if k not in self.map:
            raise Blocked("not in relay data")
        self.used += 1
        return self.map[k]

    async def get(self, url, **kw):
        return await self.request("GET", url, **kw)

    async def post(self, url, body, **kw):
        return await self.request("POST", url, json_body=body, **kw)

    async def close(self):
        pass


class RelayCache:
    def __init__(self, store=None):
        self.data: dict[str, dict] = {}     # source -> {"at": epoch, "calls": [...]}
        self.errors: dict[str, tuple] = {}  # source -> (epoch, last phone error line)
        self.store = store
        self.loaded = False

    def put(self, source: str, at: float, calls: list) -> bool:
        if source not in SOURCES or not calls:
            return False
        cur = self.data.get(source)
        if cur and cur["at"] >= at:
            return False        # keep the fresher copy
        self.data[source] = {"at": float(at), "calls": calls}
        return True

    def age(self, source: str, now: float | None = None) -> float | None:
        e = self.data.get(source)
        return None if not e else (now or time.time()) - e["at"]

    def http(self, source: str, now: float | None = None) -> tuple[ReplayHttp, float] | None:
        a = self.age(source, now)
        if a is None or a > self.max_age(source):
            return None
        return ReplayHttp(self.data[source]["calls"]), a

    @staticmethod
    def max_age(source: str) -> float:
        return ODDS_MAX_AGE_S if source in ODDS_SOURCES else MAX_AGE_S

    def stale(self, sources=SOURCES[:4], now: float | None = None) -> bool:
        return any((self.age(s, now) is None or self.age(s, now) > STALE_S) for s in sources)

    # ---- optional persistence (Supabase), so a restart does not lose the last relay run
    async def load(self):
        if self.loaded or self.store is None or not getattr(self.store, "remote", False):
            return
        self.loaded = True
        for s in SOURCES:
            try:
                rec = await self.store.get(_rid(s))
                d = (rec or {}).get("data") or {}
                if d.get("at") and d.get("gz"):
                    import base64
                    calls = json.loads(gzip.decompress(base64.b64decode(d["gz"])))
                    self.put(s, d["at"], calls)
            except Exception as e:  # noqa: BLE001
                log.warning("relay load %s failed: %s", s, type(e).__name__)

    async def persist(self, source: str):
        if self.store is None or not getattr(self.store, "remote", False) or source not in self.data:
            return
        import base64
        e = self.data[source]
        gz = base64.b64encode(gzip.compress(json.dumps(e["calls"], separators=(",", ":")).encode())).decode()
        await self.store.save(_rid(source), "arb:relay", {"at": e["at"], "gz": gz})


def _rid(source: str) -> str:
    return "arb:relay:" + source.lower().replace(" ", "-")


def parse_ingest(raw: bytes, encoding: str = "") -> dict:
    if encoding == "gzip" or raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    d = json.loads(raw)
    if not isinstance(d, dict) or not isinstance(d.get("sources"), dict):
        raise ValueError("expected {\"sources\": {...}}")
    return d
