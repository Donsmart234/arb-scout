"""One scan: all sports books (concurrently, each book sequential), then crypto/NFT modules if enabled."""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timezone

import config
import fx
from books import ALL
from markets import cex, nft, p2p
from net import Blocked, BudgetExceeded, Http
from sports import find_arbs, group_events

log = logging.getLogger("scan")


class Scanner:
    def __init__(self):
        self.books = [cls() for cls in ALL]
        self.other_status: dict = {}
        self.deals: list = []
        self.last_scan: dict = {}
        self.lock = asyncio.Lock()
        self.fx = (fx.FALLBACK, False)

    def book(self, name):
        return next(b for b in self.books if b.name == name)

    def source_names(self, state) -> list[str]:
        names = ["FX rate"] + [b.name for b in self.books]
        if state["crypto"]:
            names += list(cex.EXCHANGES) + ["Bybit P2P", "Binance P2P"]
        if state["nft"]:
            names += ["Magic Eden"]
        return names

    async def _run_book(self, b, http, sports=None, progress=None):
        if progress:
            progress.start(b.name)
        if sports:   # partial refresh: do not touch /books status
            try:
                recs = await b.fetch(http, sports)
                if progress:
                    progress.done(b.name, "ok", len({r.event_key or (r.home, r.away) for r in recs}), "events")
                return recs
            except Exception as e:  # noqa: BLE001
                if progress:
                    progress.done(b.name, "blocked", note=str(e)[:30])
                return []
        t0 = time.time()
        try:
            recs = await b.fetch(http, sports)
            b.ok, b.count, b.last_error = True, len(recs), ""
            b.events = len({r.event_key or (r.home, r.away) for r in recs})
            b.status = f"ok: {b.events} events, {len(recs)} prices"
            if getattr(b, "note", ""):
                b.status, b.ok = b.note, False
            elif not recs:
                b.ok, b.status = False, "no data (0 prices)"
            if progress:
                if b.ok:
                    progress.done(b.name, "ok", b.events, "events")
                else:
                    progress.done(b.name, "nodata", note=b.status[:30])
                progress = None
            return recs
        except Blocked as e:
            b.ok, b.count, b.status = False, 0, f"blocked ({e})"
        except BudgetExceeded:
            b.ok, b.status = False, "skipped: request budget used up"
        except Exception as e:  # noqa: BLE001
            b.ok, b.count, b.status = False, 0, f"failed: {type(e).__name__} {str(e)[:80]}"
        finally:
            b.last_scan = datetime.now(timezone.utc)
            log.info("book %s: %s (%.1fs)", b.name, b.status, time.time() - t0)
            if progress and b.ok is not None:
                if b.ok:
                    progress.done(b.name, "ok", b.events, "events")
                else:
                    note = b.status.removeprefix("blocked (").removesuffix(")")
                    progress.done(b.name, "blocked" if "blocked" in b.status else "nodata", note=note[:30])
        return []

    async def scan(self, state, min_margin: float | None = None, progress=None) -> dict:
        async with self.lock:
            min_margin = state["min"] if min_margin is None else min_margin
            http = Http(budget=config.SPORT_REQUEST_BUDGET)
            started = time.time()
            try:
                if progress:
                    progress.start("FX rate")
                self.fx = await fx.usd_ngn(http)
                if progress:
                    progress.done("FX rate", "ok" if self.fx[1] else "nodata", None, f"$1 = ₦{self.fx[0]:,.0f}",
                                  "" if self.fx[1] else "using estimate")
                results = await asyncio.gather(*(self._run_book(b, http, progress=progress) for b in self.books))
                recs = [r for rs in results for r in rs]
                events = group_events(recs)
                deals = find_arbs(events, min_margin=min_margin)
                sport_requests = http.used
            finally:
                await http.close()
            extra = []
            if state["crypto"]:
                h = Http(budget=60)
                try:
                    extra += await cex.scan(h, float(state["cbank"]), config.MIN_CRYPTO_MARGIN, self.other_status,
                                            progress=progress)
                    extra += await p2p.scan(h, float(state["bank"]), config.MIN_P2P_MARGIN, self.other_status,
                                            progress=progress)
                except Exception as e:  # noqa: BLE001
                    log.warning("crypto scan failed: %s", e)
                finally:
                    await h.close()
            if state["nft"]:
                h = Http(budget=30)
                try:
                    extra += await nft.scan(h, config.MIN_NFT_MARGIN, self.other_status, progress=progress)
                except Exception as e:  # noqa: BLE001
                    log.warning("nft scan failed: %s", e)
                finally:
                    await h.close()
            self.deals = deals + extra
            for i, d in enumerate(self.deals, 1):
                d.num = i
            self.last_scan = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                              "seconds": round(time.time() - started, 1), "prices": len(recs),
                              "events": len(events), "sport_requests": sport_requests,
                              "deals": len(self.deals)}
            return self.last_scan

    async def refresh(self, deal, progress=None):
        """Re-fetch just the books on this deal (for its sport) and recompute that event+market."""
        if deal.kind not in ("sport", "boost"):
            return None
        http = Http(budget=40)
        try:
            books = {lg.rec.book for lg in deal.legs}
            recs = []
            for b in self.books:
                if b.name in books:
                    recs += await self._run_book(b, http, [deal.data["sport"]], progress=progress)
            if progress:
                progress.start("FX rate")
            self.fx = await fx.usd_ngn(http)
            if progress:
                progress.done("FX rate", "ok" if self.fx[1] else "nodata", None, f"$1 = ₦{self.fx[0]:,.0f}")
        finally:
            await http.close()
        events = group_events(recs)
        ids = {lg.rec.event_key for lg in deal.legs if lg.rec.event_key}
        cands = [d for d in find_arbs(events, min_margin=-100)
                 if d.kind == deal.kind and d.data["market"] == deal.data["market"]
                 and d.data["line"] == deal.data["line"] and
                 (d.data["event_id"] in ids or d.title == deal.title)]
        if not cands:
            return None
        new = max(cands, key=lambda d: d.margin)
        new.num = deal.num
        return new
