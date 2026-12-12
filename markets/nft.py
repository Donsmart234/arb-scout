"""NFT floor vs bid, read-only. Only Magic Eden (Solana) has keyless public endpoints; OpenSea needs an API
key (401) and Blur has no public API, so cross-market checks are unavailable and /books says so.
What we can check honestly: Magic Eden floor listing vs the best funded Magic Eden pool (MMM) bid for the
same collection, net of marketplace fee (estimate) and creator royalty."""
from __future__ import annotations

import os
import time

import config
from models import Deal

ME = "https://api-mainnet.magiceden.dev/v2"
COLLECTIONS = [c.strip() for c in os.environ.get("NFT_COLLECTIONS", "okay_bears,mad_lads,claynosaurz,"
               "famous_fox_federation,solana_monkey_business,tensorians,froganas,retardio_cousins,sharx,"
               "quekz,bodoggos,lifinity_flares").split(",") if c.strip()]
LAMPORTS = 1e9


def pool_bid(p, now: float | None = None) -> float | None:
    """Price (SOL) a seller gets from this pool now, or None if it cannot pay / has expired."""
    now = now or time.time()
    if p.get("expiry") and p["expiry"] < now:
        return None
    if p.get("poolType") == "buy_sided" and int(p.get("buyOrdersAmount") or 0) < 1:
        return None
    spot = p.get("spotPrice", 0) / LAMPORTS
    if p.get("poolType") not in ("buy_sided", "two_sided") or spot <= 0:
        return None
    if p.get("poolType") == "two_sided":
        d = p.get("curveDelta", 0)
        spot = spot / (1 + d / 10000) if p.get("curveType") == "exp" else spot - d / LAMPORTS
    spot *= 1 - p.get("lpFeeBp", 0) / 10000
    if p.get("buysidePaymentAmount", 0) / LAMPORTS < spot or spot <= 0:
        return None
    return spot


def evaluate(symbol, stats, pools, fee_pct=None, now=None):
    fee = (config.NFT_MARKET_FEE if fee_pct is None else fee_pct) / 100
    floor = (stats or {}).get("floorPrice", 0) / LAMPORTS
    if floor <= 0:
        return None
    best, bp = None, None
    for p in (pools or {}).get("results") or []:
        b = pool_bid(p, now)
        if b and (best is None or b > best):
            best, bp = b, p
    if not best:
        return None
    royalty = bp.get("collectionSellerFeeBasisPoints", 0) / 10000 * bp.get("buysideCreatorRoyaltyBp", 0) / 10000
    cost = floor * (1 + fee)
    proceeds = best * (1 - fee - royalty)
    net = (proceeds / cost - 1) * 100
    return dict(symbol=symbol, name=bp.get("collectionName", symbol), floor=floor, bid=best, cost=cost,
                proceeds=proceeds, royalty_pct=royalty * 100, fee_pct=fee * 100, net=net,
                url=f"https://magiceden.io/marketplace/{symbol}")


async def scan(http, min_margin, status, progress=None) -> list[Deal]:
    if progress:
        progress.start("Magic Eden")
    status["OpenSea"] = {"ok": False, "status": "unavailable: API key required (401)", "at": time.time()}
    status["Blur"] = {"ok": False, "status": "unavailable: no public keyless API", "at": time.time()}
    deals, n, fails = [], 0, 0
    for sym in COLLECTIONS:
        if fails > 2:
            break
        try:
            stats = await http.get(f"{ME}/collections/{sym}/stats")
            pools = await http.get(f"{ME}/mmm/pools?collectionSymbol={sym}&limit=20&sortBy=spotPrice&sortDirection=desc")
            n += 1
        except Exception:  # noqa: BLE001
            fails += 1
            continue
        r = evaluate(sym, stats, pools)
        if r and r["net"] > 50:   # almost always a trait-only bid or stale pool, not a real floor arb
            continue
        if r and r["net"] >= min_margin:
            deals.append(Deal(kind="nft", key=f"nft|{sym}", margin=r["net"], title=f"{r['name']} (Magic Eden)",
                              data=r))
    status["Magic Eden"] = {"ok": n > 0, "status": f"{n} collections checked (same-market floor vs pool bid)"
                            if n else "failed", "at": time.time()}
    if progress:
        progress.done("Magic Eden", "ok" if n else "blocked", n, "collections")
    return deals
