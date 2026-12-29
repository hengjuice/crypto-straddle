"""Backtest a strategy on historical snapshots."""

from __future__ import annotations

import itertools
from collections.abc import Iterable
from pathlib import Path

from crypto_straddle.core import Snapshot
from crypto_straddle.engine import EventLog, RunResult, run
from crypto_straddle.execution import BrokerConfig
from crypto_straddle.strategies import Strategy
from crypto_straddle.venues import accounting_for, costs_for, rules_for


def backtest(
    source: Iterable[Snapshot],
    strategy: Strategy,
    config: BrokerConfig | None = None,
    *,
    events_path: Path | None = None,
) -> RunResult:
    """Run ``strategy`` over ``source``.

    If no config is given, fees and contract rules come from the venue recorded in the first snapshot, so a
    Derive recording is charged Derive fees without any network access. With
    ``events_path``, a step-by-step event log is written for the dashboard's replay view.
    """
    snapshots = iter(source)
    first = next(snapshots, None)
    if first is None:
        raise ValueError("historical source produced no snapshots")
    if config is None:
        config = BrokerConfig(costs=costs_for(first.venue), rules=rules_for(first.venue))
    stream = itertools.chain([first], snapshots)
    if events_path is None:
        result = run(stream, strategy, config)
    else:
        with EventLog(events_path) as events:
            events.emit(
                {
                    "type": "start",
                    "ts": first.ts,
                    "mode": "backtest",
                    "strategy": strategy.name,
                    "venue": first.venue,
                    "underlying": first.underlying,
                    "product": first.package.kind,
                    "capital": config.capital,
                }
            )
            result = run(stream, strategy, config, events=events)
    result.extra.update(
        mode="backtest", venue=first.venue, underlying=first.underlying, product=first.package.kind
    )
    result.extra.update(accounting_for(first.venue))
    return result
