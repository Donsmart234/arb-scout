"""Arbitrage maths: margin, stake split, USD caps, rounding, worst-case profit.

All splits are computed in naira. A USD leg (Stake) is converted with the live USD/NGN rate, rounded to $0.01;
naira legs are rounded to N10. Payouts are recomputed after rounding and the worst case is reported."""
from __future__ import annotations

import math
from dataclasses import dataclass


def implied_sum(odds: list[float]) -> float:
    return sum(1.0 / o for o in odds)


def margin_pct(odds: list[float]) -> float:
    """Guaranteed return on total stake (%) with an ideal, unrounded split. >0 means arbitrage."""
    s = implied_sum(odds)
    return (1.0 / s - 1.0) * 100.0


@dataclass
class SplitLeg:
    odds: float
    currency: str = "NGN"           # NGN or USD
    max_stake: float | None = None  # in currency
    stake: float = 0.0              # rounded stake, in currency
    stake_ngn: float = 0.0
    payout_ngn: float = 0.0
    capped: bool = False


@dataclass
class Split:
    legs: list
    total_ngn: float
    worst_profit_ngn: float
    best_profit_ngn: float
    worst_pct: float
    scaled: bool                    # a capped leg forced the whole split down
    fx: float


def _round_down(x: float, step: float) -> float:
    return math.floor(x / step + 1e-9) * step


def _round_near(x: float, step: float) -> float:
    return round(x / step) * step


def split(amount_ngn: float, legs: list[SplitLeg], fx: float) -> Split:
    """Split `amount_ngn` so every outcome pays the same (before rounding).
    fx = naira per 1 USD. A leg with max_stake is capped and all other legs are scaled down with it."""
    if not legs:
        raise ValueError("no legs")
    s = implied_sum([lg.odds for lg in legs])
    ideal = [amount_ngn * (1.0 / lg.odds) / s for lg in legs]
    scale = 1.0
    for lg, x in zip(legs, ideal):
        if lg.max_stake is not None:
            cap_ngn = lg.max_stake * (fx if lg.currency == "USD" else 1.0)
            if x > cap_ngn and x > 0:
                scale = min(scale, cap_ngn / x)
    scaled = scale < 1.0 - 1e-9
    out = []
    for lg, x in zip(legs, ideal):
        x *= scale
        nl = SplitLeg(odds=lg.odds, currency=lg.currency, max_stake=lg.max_stake)
        if lg.currency == "USD":
            usd = x / fx
            if lg.max_stake is not None and usd >= lg.max_stake - 1e-9:
                usd = lg.max_stake
                nl.capped = True
            nl.stake = round(_round_near(usd, 0.01), 2)
            if lg.max_stake is not None and nl.stake > lg.max_stake:
                nl.stake = round(_round_down(usd, 0.01), 2)
            nl.stake_ngn = nl.stake * fx
        else:
            nl.stake = _round_near(x, 10.0)
            if lg.max_stake is not None and nl.stake > lg.max_stake:
                nl.stake = _round_down(lg.max_stake, 10.0)
                nl.capped = True
            nl.stake_ngn = nl.stake
        nl.payout_ngn = nl.stake_ngn * lg.odds
        out.append(nl)
    total = sum(lg.stake_ngn for lg in out)
    payouts = [lg.payout_ngn for lg in out]
    worst = min(payouts) - total
    best = max(payouts) - total
    return Split(legs=out, total_ngn=total, worst_profit_ngn=worst, best_profit_ngn=best,
                 worst_pct=(worst / total * 100.0) if total else 0.0, scaled=scaled, fx=fx)
