"""Backtest a strategy on historical snapshots."""

from __future__ import annotations

import itertools
from collections.abc import Iterable

from crypto_straddle.core import Snapshot
from crypto_straddle.engine import RunResult, run
from crypto_straddle.execution import BrokerConfig
from crypto_straddle.strategies import Strategy
from crypto_straddle.venues import costs_for


def backtest(source: Iterable[Snapshot], strategy: Strategy, config: BrokerConfig | None = None) -> RunResult:
    """Run ``strategy`` over ``source``.

    If no config is given, fees come from the venue recorded in the first snapshot, so a
    Derive recording is charged Derive fees without any network access.
    """
    snapshots = iter(source)
    first = next(snapshots, None)
    if first is None:
        raise ValueError("historical source produced no snapshots")
    if config is None:
        config = BrokerConfig(costs=costs_for(first.venue))
    result = run(itertools.chain([first], snapshots), strategy, config)
    result.extra["venue"] = first.venue
    result.extra["underlying"] = first.underlying
    return result
