"""Optional: ask GitHub Actions to run the relay workflow now (workflow_dispatch). Needs GH_DISPATCH_TOKEN
(a token allowed to run Actions on the repo). Without it, nothing happens. Token never logged."""
from __future__ import annotations

import logging
import os
import time

import aiohttp

log = logging.getLogger("gh")
MIN_GAP_S = 10 * 60
_last = 0.0


def enabled() -> bool:
    return bool(os.environ.get("GH_DISPATCH_TOKEN", "").strip())


async def dispatch(now: float | None = None) -> bool:
    global _last
    tok = os.environ.get("GH_DISPATCH_TOKEN", "").strip()
    now = now or time.time()
    if not tok or now - _last < MIN_GAP_S:
        return False
    repo = os.environ.get("GH_REPO", "Donsmart234/arb-scout").strip()
    wf = os.environ.get("GH_WORKFLOW", "scan.yml").strip()
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as s:
            async with s.post(f"https://api.github.com/repos/{repo}/actions/workflows/{wf}/dispatches",
                              json={"ref": "main"},
                              headers={"Authorization": f"Bearer {tok}", "Accept": "application/vnd.github+json",
                                       "X-GitHub-Api-Version": "2022-11-28"}) as r:
                ok = r.status == 204
                if not ok:
                    log.warning("workflow dispatch failed: HTTP %s", r.status)
    except Exception as e:  # noqa: BLE001
        log.warning("workflow dispatch failed: %s", type(e).__name__)
        return False
    if ok:
        _last = now
    return ok
