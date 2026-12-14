"""One scan: all sports books (concurrently, each book sequential). The product is sportsbooks only: the crypto/NFT
modules run only if config.CRYPTO_ON / NFT_ON are switched back on (both off by default)."""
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
from relay import PHONE_ONLY, RelayCache, age_text
from sports import find_arbs, group_events

log = logging.getLogger("scan")


def edge_cap(d) -> float:
    return float(config.MAX_BOOST_EDGE_PCT if d.kind == "boost" else config.MAX_EDGE_PCT)


def is_suspect(d) -> bool:
    return d.kind in ("sport", "boost") and float(d.margin) > edge_cap(d)


def suspect_info(d) -> dict:
    legs = []
    for lg in getattr(d, "legs", []) or []:
        r = lg.rec
        legs.append({"book": r.book, "event": f"{r.home} vs {r.away}", "tournament": r.tournament,
                     "start": r.start_utc.isoformat(timespec="minutes"), "market": r.market, "line": r.line,
                     "outcome": r.outcome, "odds": r.odds})
    return {"title": d.title, "margin": round(float(d.margin), 2), "kind": d.kind, "legs": legs,
            "reason": f"edge over {edge_cap(d):g}%: not queued (likely two different events or a bad price)"}


def split_suspects(deals: list) -> tuple[list, list]:
    """Sanity cap: an edge over config.MAX_EDGE_PCT never reaches the review queue."""
    ok, bad = [], []
    for d in deals:
        if is_suspect(d):
            bad.append(suspect_info(d))
            log.warning("suspect edge %.1f%% held back: %s", d.margin, d.title)
        else:
            ok.append(d)
    return ok, bad


class Scanner:
    def __init__(self, relay: RelayCache | None = None):
        self.relay = relay if relay is not None else RelayCache()
        self.relay_used: dict[str, str] = {}
        self.books = [cls() for cls in ALL]
        self.other_status: dict = {}
        self.deals: list = []
        self.suspects: list = []    # edges over config.MAX_EDGE_PCT: never queued, shown to the owner in /diag
        self.last_scan: dict = {}
        self.lock = asyncio.Lock()
        self.fx = (fx.FALLBACK, False)

    def relay_needed(self) -> list[str]:
        """Relay sources the server could not read directly last time (Stake/SportyBet before the first scan)."""
        from relay import SOURCES
        out = []
        for b in self.books:
            if b.name in SOURCES and (b.ok is None or b.ok is False or "via relay" in b.status):
                out.append(b.name)
        for k in (("Binance", "Bybit P2P") if config.CRYPTO_ON else ()):
            st = self.other_status.get(k)
            if st and (not st.get("ok") or "via relay" in st.get("status", "")):
                out.append(k)
        return out

    def book_status(self) -> dict:
        """Per book: ok / stale / blocked / off / not scanned, with event and price counts (for /diag)."""
        out = {}
        for b in self.books:
            st = b.status or ""
            if b.ok:
                k = "ok"
            elif b.ok is None:
                k = "off" if "switched off" in st else "not scanned"
            elif "stale" in st:
                k = "stale"
            else:
                k = "blocked"
            out[b.name] = {"status": k, "events": int(getattr(b, "events", 0) or 0) if b.ok else 0,
                           "prices": int(b.count or 0) if b.ok else 0, "detail": st[:200],
                           "last_scan": b.last_scan.isoformat(timespec="seconds") if b.last_scan else None}
        return out

    def stake_boosts(self) -> str:
        """/diag line: 'ok, N boosts' or 'blocked (reason)'. Source: Stake's public GraphQL fixture incentives
        (type ENHANCED_PRICE); Stake's promotions page is behind a Cloudflare challenge, so it is not read."""
        b = next((x for x in self.books if x.name == "Stake"), None)
        if b is None or b.ok is None:
            return "not scanned"
        if not b.ok:
            return f"blocked ({b.status[:120]})"
        return f"ok, {int(getattr(b, 'boosts', 0) or 0)} boosts"

    def book(self, name):
        return next(b for b in self.books if b.name == name)

    def source_names(self, state) -> list[str]:
        names = ["FX rate"] + [b.name for b in self.books]
        if state["crypto"] and config.CRYPTO_ON:
            names += list(cex.EXCHANGES) + ["Bybit P2P", "Binance P2P"]
        if state["nft"] and config.NFT_ON:
            names += ["Magic Eden"]
        return names

    async def _fetch(self, b, http, sports=None):
        """Direct fetch; when the source blocks this server, replay the latest relay run (GitHub runner).
        Returns (recs, via) where via is '' or 'via relay, 12 min old'."""
        try:
            return await b.fetch(http, sports), ""
        except Exception as direct:  # noqa: BLE001
            got = self.relay.http(b.name)
            if not got:
                a = self.relay.age(b.name)
                if a is not None:
                    raise Blocked(f"relay data {age_text(a)}, too stale to trust") from None
                raise
            rh, age = got
            try:
                recs = await b.fetch(rh, sports)
            except Exception:  # noqa: BLE001
                raise direct from None
            log.info("book %s: direct failed (%s), using relay data %s", b.name, str(direct)[:60], age_text(age))
            for r in recs:
                if not r.note:
                    r.note = f"Relayed price ({age_text(age)}). Confirm it on the site"
            return recs, f"via relay, {age_text(age)}"

    async def _run_book(self, b, http, sports=None, progress=None):
        if progress:
            progress.start(b.name)
        if sports:   # partial refresh: do not touch /books status
            try:
                recs, via = await self._fetch(b, http, sports)
                if progress:
                    progress.done(b.name, "ok", len({r.event_key or (r.home, r.away) for r in recs}),
                                  "events" + (f" · {via}" if via else ""))
                return recs
            except Exception as e:  # noqa: BLE001
                if progress:
                    progress.done(b.name, "blocked", note=str(e)[:30])
                return []
        t0 = time.time()
        try:
            recs, via = await self._fetch(b, http, sports)
            b.ok, b.count, b.last_error = True, len(recs), ""
            b.events = len({r.event_key or (r.home, r.away) for r in recs})
            b.status = f"ok: {b.events} events, {len(recs)} prices" + (f" · {via}" if via else "")
            if b.name == "Stake":
                b.boosts = len({(r.event_key or (r.home, r.away), r.market, r.line) for r in recs if r.boosted})
            if via:
                self.relay_used[b.name] = via
            if getattr(b, "note", ""):
                b.status, b.ok = b.note, False
            elif not recs:
                b.ok, b.status = False, "no data (0 prices)"
            if progress:
                if b.ok:
                    progress.done(b.name, "ok", b.events, "events" + (f" · {via}" if via else ""))
                else:
                    progress.done(b.name, "nodata", note=b.status[:30])
                progress = None
            return recs
        except Blocked as e:
            b.ok, b.count, b.status = False, 0, f"blocked ({e})"
            if b.name in PHONE_ONLY and "stale" not in str(e):
                b.status = ("Nigeria only: turn on phone relay" if b.name != "Nairabet"
                            else "server blocked (HTTP 403): turn on phone relay")
                err = self.relay.errors.get(b.name)
                if err and time.time() - err[0] < 3600:
                    b.status = f"phone relay could not read it: {err[1][:300]}"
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
            self.relay_used = {}
            await self.relay.load()
            http = Http(budget=config.SPORT_REQUEST_BUDGET)
            started = time.time()
            try:
                if progress:
                    progress.start("FX rate")
                self.fx = await fx.usd_ngn(http)
                if progress:
                    progress.done("FX rate", "ok" if self.fx[1] else "nodata", None, f"$1 = ₦{self.fx[0]:,.0f}",
                                  "" if self.fx[1] else "using estimate")
                off = set(state.data.get("books_off") or [])
                for b in self.books:
                    if b.name in off:
                        b.ok, b.status, b.count, b.events = None, "switched off by the owner", 0, 0
                results = await asyncio.gather(*(self._run_book(b, http, progress=progress)
                                                 for b in self.books if b.name not in off))
                recs = [r for rs in results for r in rs]
                events = group_events(recs)
                deals = find_arbs(events, min_margin=min_margin)
                deals, self.suspects = split_suspects(deals)
                sport_requests = http.used
            finally:
                await http.close()
            extra = []
            if state["crypto"] and config.CRYPTO_ON:
                h = Http(budget=60)
                try:
                    extra += await cex.scan(h, float(state["cbank"]), config.MIN_CRYPTO_MARGIN, self.other_status,
                                            progress=progress, relay=self.relay)
                    extra += await p2p.scan(h, float(state["bank"]), config.MIN_P2P_MARGIN, self.other_status,
                                            progress=progress, relay=self.relay)
                except Exception as e:  # noqa: BLE001
                    log.warning("crypto scan failed: %s", e)
                finally:
                    await h.close()
            if state["nft"] and config.NFT_ON:
                h = Http(budget=30)
                try:
                    extra += await nft.scan(h, config.MIN_NFT_MARGIN, self.other_status, progress=progress)
                except Exception as e:  # noqa: BLE001
                    log.warning("nft scan failed: %s", e)
                finally:
                    await h.close()
            for k in ("Binance", "Bybit P2P"):
                st = (self.other_status.get(k) or {}).get("status", "")
                if state["crypto"] and config.CRYPTO_ON and "via relay, " in st:
                    self.relay_used[k] = "via relay, " + st.split("via relay, ", 1)[1]
            self.deals = deals + extra
            for i, d in enumerate(self.deals, 1):
                d.num = i
            self.last_scan = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                              "seconds": round(time.time() - started, 1), "prices": len(recs),
                              "events": len(events), "sport_requests": sport_requests,
                              "deals": len(self.deals), "suspect": len(self.suspects),
                              "relay": dict(self.relay_used)}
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
