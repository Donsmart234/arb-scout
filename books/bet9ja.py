"""Bet9ja desktop feapi. Akamai returns 403 from the sandbox (US IP), so no real sample exists to build a
parser against. The adapter probes the endpoint at runtime and reports blocked / reachable-but-unparsed in
/books; it returns no odds until a real sample is captured (from Render Frankfurt) and a parser is added."""
from __future__ import annotations

from books.base import Book

PROBE = "https://sports.bet9ja.com/desktop/feapi/PalimpsestAjax/GetEventsInDailyBundleV3?DISP=0&v_cache_version=1"


class Bet9ja(Book):
    name = "Bet9ja"

    async def fetch(self, http, sports=None):
        data = await http.get(PROBE)
        self.note = f"reachable (keys: {', '.join(list(data)[:5]) if isinstance(data, dict) else type(data).__name__}); parser pending"
        return []
