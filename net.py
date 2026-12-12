"""Polite shared HTTP client: small concurrency, 15 s timeouts, a request budget, browser-like UA.
No challenge solving, no proxies: a book that answers with a block/challenge is just reported as blocked."""
from __future__ import annotations

import asyncio
import json
import logging

import aiohttp

import config

log = logging.getLogger("http")


class Blocked(Exception):
    pass


class BudgetExceeded(Exception):
    pass


CHALLENGE_MARKERS = ("cf-chl", "challenge-platform", "Just a moment", "Access Denied", "/en/block",
                     "Attention Required", "captcha")


class Http:
    def __init__(self, budget: int = config.SPORT_REQUEST_BUDGET, concurrency: int = config.CONCURRENCY):
        self.sem = asyncio.Semaphore(concurrency)
        self.budget = budget
        self.used = 0
        self._session: aiohttp.ClientSession | None = None

    async def session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=config.TIMEOUT_S),
                headers={"User-Agent": config.UA, "Accept": "application/json, text/plain, */*",
                         "Accept-Language": "en-US,en;q=0.9"})
        return self._session

    async def close(self):
        if self._session and not self._session.closed:
            await self._session.close()

    async def request(self, method: str, url: str, *, headers=None, json_body=None, allow_redirects=False):
        if self.used >= self.budget:
            raise BudgetExceeded(url)
        self.used += 1
        s = await self.session()
        async with self.sem:
            async with s.request(method, url, headers=headers, json=json_body,
                                 allow_redirects=allow_redirects) as r:
                text = await r.text(errors="replace")
                loc = r.headers.get("Location", "")
                if r.status in (301, 302, 303, 307, 308):
                    raise Blocked(f"redirect {r.status} to {loc[:80]}")
                if r.status in (401, 403, 429, 451, 503) or (
                        r.status != 200 and any(m in text[:3000] for m in CHALLENGE_MARKERS)):
                    raise Blocked(f"HTTP {r.status}")
                if r.status != 200:
                    raise RuntimeError(f"HTTP {r.status}")
                if any(m in text[:400] for m in ("challenge-platform", "Just a moment")):
                    raise Blocked("challenge page")
                try:
                    return json.loads(text)
                except ValueError as e:
                    raise RuntimeError("not JSON") from e

    async def get(self, url, **kw):
        return await self.request("GET", url, **kw)

    async def post(self, url, body, **kw):
        return await self.request("POST", url, json_body=body, **kw)
