"""When to trade. Register new strategies in ``STRATEGIES``."""

from __future__ import annotations

from collections.abc import Callable

from crypto_straddle.strategies.base import Context, Decision, Side, Strategy
from crypto_straddle.strategies.flat import StayFlat
from crypto_straddle.strategies.indicators import SpotHistory
from crypto_straddle.strategies.vol_gap import VolGap

STRATEGIES: dict[str, Callable[[], Strategy]] = {
    "vol-gap": VolGap,
    "flat": StayFlat,
}


def make_strategy(name: str) -> Strategy:
    try:
        return STRATEGIES[name]()
    except KeyError:
        raise ValueError(f"unknown strategy {name!r}; choose from {sorted(STRATEGIES)}") from None


__all__ = ["STRATEGIES", "Context", "Decision", "Side", "SpotHistory", "StayFlat", "Strategy", "VolGap", "make_strategy"]
