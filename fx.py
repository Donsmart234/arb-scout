"""Live USD/NGN from open.er-api.com, cached 6 h."""
from __future__ import annotations

import os
import time

URL = "https://open.er-api.com/v6/latest/USD"
TTL = 6 * 3600
_cache = {"rate": None, "at": 0.0, "src": ""}
FALLBACK = float(os.environ.get("FX_FALLBACK_NGN", "1500"))


async def usd_ngn(http) -> tuple[float, bool]:
    """Return (rate, live). live=False means the fallback estimate is used."""
    if _cache["rate"] and time.time() - _cache["at"] < TTL:
        return _cache["rate"], True
    try:
        d = await http.get(URL)
        rate = float(d["rates"]["NGN"])
        if d.get("result") == "success" and rate > 0:
            _cache.update(rate=rate, at=time.time(), src=URL)
            return rate, True
    except Exception:  # noqa: BLE001
        pass
    if _cache["rate"]:
        return _cache["rate"], True
    return FALLBACK, False


def set_rate(rate: float):
    _cache.update(rate=rate, at=time.time())
