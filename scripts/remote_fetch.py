"""Relay fetcher, run on a GitHub Actions runner (or any machine the sources accept).

Fetches the public JSON of the sources that block the Render server (Stake, SportyBet, Bet9ja, 1xBet, BetKing and
the other books in relay.SOURCES, Binance spot tickers, Bybit P2P) with the same polite client the bot uses, records the raw responses and POSTs them (gzip JSON) to
<ARB_SCOUT_URL>/ingest with the X-Scan-Token header. No proxies, no captcha/challenge solving: a source that
blocks the runner too is simply skipped and reported.

Env: ARB_SCOUT_URL (default https://arb-scout.onrender.com), SCAN_TOKEN (required unless --dry-run).
Usage: python scripts/remote_fetch.py [--only Stake,SportyBet] [--dry-run]"""
from __future__ import annotations

import argparse
import asyncio
import gzip
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import aiohttp  # noqa: E402

from books.bangbet import BangBet  # noqa: E402
from books.bet9ja import Bet9ja  # noqa: E402
from books.betking import BetKing  # noqa: E402
from books.nairabet import Nairabet  # noqa: E402
from books.onexfamily import Melbet, TwentyTwoBet  # noqa: E402
from books.onexbet import OneXBet  # noqa: E402
from books.sportybet import SportyBet  # noqa: E402
from books.stake import Stake  # noqa: E402
from markets import cex, p2p  # noqa: E402
from relay import SOURCES, RecordingHttp  # noqa: E402

BOOKS = {"Stake": Stake, "SportyBet": SportyBet, "Bet9ja": Bet9ja, "1xBet": OneXBet, "BetKing": BetKing,
         "BangBet": BangBet, "Nairabet": Nairabet, "22Bet": TwentyTwoBet, "Melbet": Melbet}
BINANCE_KEEP = ("symbol", "bidPrice", "askPrice", "bidQty", "askQty", "quoteVolume")


def trim_binance(url, data):
    if isinstance(data, list):
        return [{k: r.get(k) for k in BINANCE_KEEP} for r in data if str(r.get("symbol", "")).endswith("USDT")]
    return data


async def grab(name: str) -> tuple[list, str]:
    """Returns (recorded calls, status line)."""
    http = RecordingHttp(budget=200, trim=trim_binance if name == "Binance" else None)
    t0 = time.time()
    try:
        if name in BOOKS:
            book = BOOKS[name]()
            recs = await book.fetch(http)
            msg = f"{len(recs)} prices"
        elif name == "Binance":
            urls, parser = cex.TICKERS["Binance"]
            err = None
            for u in urls:
                try:
                    n = len(parser(await http.get(u)))
                    break
                except Exception as e:  # noqa: BLE001
                    err = e
            else:
                raise err
            msg = f"{n} USDT pairs"
        elif name == "Bybit P2P":
            ads = await p2p.fetch_bybit(http, 0)
            msg = f"{len(ads['buy'])} buy / {len(ads['sell'])} sell ads"
        else:
            raise ValueError("unknown source")
        return http.calls, f"ok: {msg}, {len(http.calls)} calls, {time.time() - t0:.0f}s"
    except Exception as e:  # noqa: BLE001
        return [], f"FAILED: {type(e).__name__} {str(e)[:350]}"
    finally:
        await http.close()


async def main(only: list[str], dry: bool, out: str | None) -> int:
    results = await asyncio.gather(*(grab(n) for n in only))
    sources, errors, at = {}, {}, time.time()
    for name, (calls, line) in zip(only, results):
        print(f"{name}: {line}")
        if calls:
            sources[name] = {"at": at, "calls": calls}
        else:
            errors[name] = line[:400]
    body = gzip.compress(json.dumps({"sources": sources, "errors": errors, "at": at},
                                    separators=(",", ":")).encode())
    print(f"payload: {len(sources)} sources, {len(body) / 1024:.0f} KB gzip")
    if out:
        Path(out).write_bytes(body)
    if dry or not (sources or errors):
        return 0 if sources else 1
    url = os.environ.get("ARB_SCOUT_URL", "https://arb-scout.onrender.com").rstrip("/") + "/ingest"
    tok = os.environ.get("SCAN_TOKEN", "").strip()
    if not tok:
        print("SCAN_TOKEN is not set")
        return 2
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=120)) as s:
        for attempt in range(3):
            try:
                async with s.post(url, data=body, headers={"X-Scan-Token": tok, "X-Encoding": "gzip",
                                                           "Content-Type": "application/octet-stream"}) as r:
                    print(f"ingest: HTTP {r.status} {(await r.text())[:300]}")
                    if r.status == 200:
                        return 0
            except Exception as e:  # noqa: BLE001
                print(f"ingest attempt {attempt + 1} failed: {type(e).__name__}")
            await asyncio.sleep(10)
    return 3


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default=",".join(SOURCES))
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--out", default=None, help="also write the gzip payload here")
    a = ap.parse_args()
    names = [n.strip() for n in a.only.split(",") if n.strip()]
    sys.exit(asyncio.run(main(names, a.dry_run, a.out)))
