import math

import pytest
from builders import snapshot, strangle

from crypto_straddle.market import SECONDS_PER_YEAR
from crypto_straddle.metrics import max_drawdown, sharpe
from crypto_straddle.strategy import Side, SpotHistory, VolGap


def history_with_vol(per_step: float, step_seconds: float, n: int = 60) -> SpotHistory:
    h = SpotHistory()
    price = 60_000.0
    for i in range(n):
        h.add(i * step_seconds, price)
        price *= math.exp(per_step if i % 2 == 0 else -per_step)
    return h


def test_realized_vol_uses_real_elapsed_time():
    fast = history_with_vol(0.001, 1.0)
    slow = history_with_vol(0.001, 4.0)
    expected = math.sqrt(0.001**2 * SECONDS_PER_YEAR)
    assert fast.realized_vol(3600) == pytest.approx(expected)
    assert slow.realized_vol(3600) == pytest.approx(expected / 2)  # same moves over 4x the time


def test_realized_vol_needs_enough_points_and_ignores_out_of_order():
    h = SpotHistory()
    h.add(10.0, 60_000)
    h.add(5.0, 61_000)  # older than the last point: dropped
    assert len(h) == 1
    assert h.realized_vol(3600) is None


def test_vol_gap_goes_long_when_realized_beats_implied_and_holds_until_gap_closes():
    strat = VolGap(min_points=10, entry=0.2, min_hours_to_expiry=0)
    hot = history_with_vol(0.00015, 1.0)  # ~84% annualized
    assert strat.decide(snapshot(100, s=strangle(iv=0.5)), hot).side is Side.LONG
    assert strat.decide(snapshot(101, s=strangle(iv=0.8)), hot).side is Side.LONG  # gap shrank but still > 0
    assert strat.decide(snapshot(102, s=strangle(iv=1.0)), hot).side is Side.FLAT  # gap closed


def test_vol_gap_goes_short_when_implied_is_rich_and_respects_filters():
    calm = history_with_vol(0.00002, 1.0)  # ~11% annualized
    assert VolGap(min_points=10, min_hours_to_expiry=0).decide(snapshot(100, s=strangle(iv=0.6)), calm).side is Side.SHORT
    wide = strangle(call_bid=100, call_ask=520, iv=0.6)
    assert VolGap(min_points=10, min_hours_to_expiry=0).decide(snapshot(100, s=wide), calm).side is Side.FLAT
    assert VolGap(min_points=10, min_hours_to_expiry=0).decide(snapshot(100, s=strangle(iv=None)), calm).side is Side.FLAT


def test_sharpe_scales_with_real_step_length():
    equity = [100, 101, 100.5, 102, 103]
    one_second = sharpe([0, 1, 2, 3, 4], equity)
    four_seconds = sharpe([0, 4, 8, 12, 16], equity)
    assert four_seconds == pytest.approx(one_second / 2)
    assert sharpe([0, 1], [100, 101]) is None


def test_max_drawdown():
    assert max_drawdown([100, 120, 90, 130]) == pytest.approx(0.25)
