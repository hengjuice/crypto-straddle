import math

import pytest
from builders import snapshot, strangle

from crypto_straddle.core import SECONDS_PER_YEAR
from crypto_straddle.strategies import Context, Side, SpotHistory, StayFlat, VolGap, make_strategy


def history_with_vol(per_step: float, step_seconds: float, n: int = 60) -> SpotHistory:
    h = SpotHistory()
    price = 60_000.0
    for i in range(n):
        h.add(i * step_seconds, price)
        price *= math.exp(per_step if i % 2 == 0 else -per_step)
    return h


def context(history: SpotHistory) -> Context:
    return Context(spot_history=history)


def test_realized_vol_uses_real_elapsed_time():
    expected = math.sqrt(0.001**2 * SECONDS_PER_YEAR)
    assert history_with_vol(0.001, 1.0).realized_vol(3600) == pytest.approx(expected)
    assert history_with_vol(0.001, 4.0).realized_vol(3600) == pytest.approx(
        expected / 2
    )  # same moves, 4x the time


def test_realized_vol_needs_enough_points_and_ignores_out_of_order():
    h = SpotHistory()
    h.add(10.0, 60_000)
    h.add(5.0, 61_000)
    assert len(h) == 1
    assert h.realized_vol(3600) is None


def test_vol_gap_goes_long_when_realized_beats_implied_and_holds_until_gap_closes():
    strat = VolGap(min_points=10, entry=0.2, min_hours_to_expiry=0)
    hot = context(history_with_vol(0.00015, 1.0))  # ~84% annualized
    assert strat.decide(snapshot(100, package=strangle(iv=0.5)), hot).side is Side.LONG
    assert (
        strat.decide(snapshot(101, package=strangle(iv=0.8)), hot).side is Side.LONG
    )  # gap shrank, still positive
    assert (
        strat.decide(snapshot(102, package=strangle(iv=1.0)), hot).side is Side.FLAT
    )  # gap closed


def test_vol_gap_goes_short_when_implied_is_rich_and_respects_filters():
    calm = context(history_with_vol(0.00002, 1.0))  # ~11% annualized
    make = lambda: VolGap(min_points=10, min_hours_to_expiry=0)  # noqa: E731
    assert make().decide(snapshot(100, package=strangle(iv=0.6)), calm).side is Side.SHORT
    assert (
        make().decide(snapshot(100, package=strangle(call_bid=100, iv=0.6)), calm).side is Side.FLAT
    )  # too wide
    assert make().decide(snapshot(100, package=strangle(iv=None)), calm).side is Side.FLAT  # no IV


def test_flat_strategy_and_registry():
    assert StayFlat().decide(snapshot(1.0), Context()).side is Side.FLAT
    assert isinstance(make_strategy("vol-gap"), VolGap)
    with pytest.raises(ValueError, match="unknown strategy"):
        make_strategy("moon")
