"""When to trade.

- ``interface.py``  what every strategy must implement (Strategy, Decision, Side, Context)
- ``signals/``      reusable building blocks, e.g. realized volatility
- ``library/``      the strategies themselves, one per file

Register new strategies in ``STRATEGIES`` below.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from crypto_straddle.strategies.interface import Context, Decision, Side, Strategy
from crypto_straddle.strategies.library import StayFlat, VolGap
from crypto_straddle.strategies.signals import SpotHistory

STRATEGIES: dict[str, Callable[..., Strategy]] = {
    "vol-gap": VolGap,
    "flat": StayFlat,
}


def make_strategy(name: str, **params: Any) -> Strategy:
    """Build a registered strategy, overriding its default parameters with ``params``."""
    try:
        factory = STRATEGIES[name]
    except KeyError:
        raise ValueError(f"unknown strategy {name!r}; choose from {sorted(STRATEGIES)}") from None
    return factory(**params)


__all__ = [
    "STRATEGIES",
    "Context",
    "Decision",
    "Side",
    "SpotHistory",
    "StayFlat",
    "Strategy",
    "VolGap",
    "make_strategy",
]
