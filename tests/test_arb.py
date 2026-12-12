import pytest

from arb import SplitLeg, margin_pct, split


def test_margin_two_way():
    assert margin_pct([2.1, 2.1]) == pytest.approx(5.0)
    assert margin_pct([1.9, 1.9]) < 0


def test_margin_three_way():
    m = margin_pct([3.2, 3.6, 3.4])
    s = 1 / 3.2 + 1 / 3.6 + 1 / 3.4
    assert m == pytest.approx((1 / s - 1) * 100)


def test_split_equalises_payouts_and_rounds_to_10_naira():
    sp = split(70000, [SplitLeg(2.1), SplitLeg(2.1)], fx=1500)
    assert all(lg.stake % 10 == 0 for lg in sp.legs)
    assert sp.total_ngn == 70000
    assert sp.worst_profit_ngn == pytest.approx(70000 * 0.05, abs=25)


def test_split_three_way_worst_case_after_rounding():
    legs = [SplitLeg(3.3), SplitLeg(3.6), SplitLeg(3.5)]
    sp = split(10000, legs, fx=1500)
    payouts = [lg.stake * o for lg, o in zip(sp.legs, (3.3, 3.6, 3.5))]
    assert sp.worst_profit_ngn == pytest.approx(min(payouts) - sp.total_ngn)
    assert sp.best_profit_ngn == pytest.approx(max(payouts) - sp.total_ngn)


def test_usd_leg_conversion_and_cent_rounding():
    sp = split(70000, [SplitLeg(2.35, "USD", 30), SplitLeg(2.48)], fx=1384.44)
    usd = sp.legs[0]
    assert round(usd.stake, 2) == usd.stake
    assert usd.stake_ngn == pytest.approx(usd.stake * 1384.44)
    assert not sp.scaled          # $25.96 < $30


def test_boost_cap_30_scales_other_legs():
    sp = split(200000, [SplitLeg(3.72, "USD", 30), SplitLeg(1.57)], fx=1500)
    assert sp.scaled
    assert sp.legs[0].stake == 30.0 and sp.legs[0].capped
    # other leg scaled to (roughly) match the capped leg's payout
    assert sp.legs[1].stake * 1.57 == pytest.approx(30 * 1500 * 3.72, rel=0.002)
    assert sp.total_ngn < 200000
    assert sp.worst_profit_ngn > 0


def test_cap_never_exceeded_by_rounding():
    sp = split(10_000_000, [SplitLeg(2.0, "USD", 30), SplitLeg(2.2)], fx=1499.99)
    assert sp.legs[0].stake <= 30
