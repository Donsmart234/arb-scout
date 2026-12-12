"""Optional durable storage in Supabase (PostgREST), table public.fra_records shared with the owner's other bots.
Arb Scout rows use ids and kinds prefixed 'arb:' (arb:state, arb:relay:<source>).
Enabled only when SUPABASE_URL and SUPABASE_KEY (or SUPABASE_SERVICE_KEY) are set. Keys are never logged."""
from __future__ import annotations

import asyncio
import logging
import os
from datetime import datetime, timezone

import aiohttp

log = logging.getLogger("store")
TABLE = "fra_records"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class Store:
    def __init__(self, url: str | None = None, key: str | None = None):
        self.url = (url if url is not None else os.environ.get("SUPABASE_URL", "")).strip().rstrip("/")
        self.key = (key if key is not None else (os.environ.get("SUPABASE_KEY") or
                                                 os.environ.get("SUPABASE_SERVICE_KEY") or "")).strip()
        self.remote = bool(self.url and self.key)
        self.last_error = ""

    def _headers(self) -> dict:
        h = {"apikey": self.key, "Content-Type": "application/json"}
        if not self.key.startswith("sb_"):
            h["Authorization"] = f"Bearer {self.key}"
        return h

    async def _req(self, method, params, json_body=None, prefer=None):
        h = self._headers()
        if prefer:
            h["Prefer"] = prefer
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as s:
            async with s.request(method, f"{self.url}/rest/v1/{TABLE}", params=params, json=json_body,
                                 headers=h) as r:
                text = await r.text()
                if r.status >= 300:
                    raise RuntimeError(f"HTTP {r.status} {text[:160]}")
                return await r.json(content_type=None) if text else None

    async def get(self, rid: str) -> dict | None:
        for attempt in range(3):
            try:
                rows = await self._req("GET", {"id": f"eq.{rid}", "select": "*"})
                return rows[0] if rows else None
            except Exception as e:  # noqa: BLE001
                self.last_error = f"{type(e).__name__} {str(e)[:120]}"
                await asyncio.sleep(1.5 * (attempt + 1))
        raise RuntimeError(f"store unreachable: {self.last_error}")

    async def save(self, rid: str, kind: str, data: dict) -> bool:
        rec = {"id": rid, "kind": kind, "status": "ok", "data": data, "updated_at": _now_iso()}
        for attempt in range(3):
            try:
                await self._req("POST", {"on_conflict": "id"}, rec, prefer="resolution=merge-duplicates,return=minimal")
                return True
            except Exception as e:  # noqa: BLE001
                self.last_error = f"{type(e).__name__} {str(e)[:120]}"
                await asyncio.sleep(1.5 * (attempt + 1))
        log.warning("save %s failed: %s", rid, self.last_error)
        return False


class MemoryStore:
    """In-memory stand-in with the same interface (tests)."""

    def __init__(self):
        self.remote = True
        self.rows: dict = {}
        self.fail_save = False

    async def get(self, rid):
        return self.rows.get(rid)

    async def save(self, rid, kind, data):
        if self.fail_save:
            return False
        self.rows[rid] = {"id": rid, "kind": kind, "data": data}
        return True
