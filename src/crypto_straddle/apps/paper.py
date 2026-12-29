"""Paper-trade a strategy on live data, recording everything it sees."""

from __future__ import annotations

import time
from dataclasses import asdict, replace
from pathlib import Path

from crypto_straddle.data import LiveFeed, RecordingWriter, StreamStats, stream
from crypto_straddle.engine import EVENTS_FILE, EventLog, RunResult, run
from crypto_straddle.execution import BrokerConfig, HedgeConfig
from crypto_straddle.strategies import Strategy
from crypto_straddle.venues import accounting_for, perp_costs_for


def paper_trade(
    feed: LiveFeed,
    strategy: Strategy,
    *,
    minutes: float,
    out_dir: Path,
    interval: float = 1.0,
    config: BrokerConfig | None = None,
    hedge: HedgeConfig | None = None,
) -> tuple[RunResult | None, StreamStats]:
    """Trade live for ``minutes``.

    While running, ``out_dir`` receives ``snapshots.jsonl`` (replayable with the backtester)
    and ``events.jsonl`` (followed live by the dashboard). Returns ``(None, stats)`` if no
    snapshot was collected at all. ``hedge`` turns on the paper delta hedge and needs a feed
    created with ``include_perpetual=True``.
    """
    config = replace(config or BrokerConfig(), costs=feed.venue.costs())
    if hedge is not None:
        if not feed.include_perpetual:
            raise ValueError("delta hedging needs a feed with include_perpetual=True")
        if hedge.costs is None:
            hedge = replace(hedge, costs=perp_costs_for(feed.venue.name))
    stats = StreamStats()
    with (
        RecordingWriter(out_dir / "snapshots.jsonl") as recorder,
        EventLog(out_dir / EVENTS_FILE) as events,
    ):
        events.emit(
            {
                "type": "start",
                "ts": time.time(),
                "mode": "paper",
                "strategy": strategy.name,
                "venue": feed.venue.name,
                "underlying": feed.underlying,
                "product": feed.product.name,
                "capital": config.capital,
                "planned_seconds": minutes * 60,
                **({"delta_hedge": True} if hedge is not None else {}),
            }
        )
        snapshots = stream(
            feed, seconds=minutes * 60, interval=interval, recorder=recorder, stats=stats
        )
        try:
            result = run(snapshots, strategy, config, events=events, hedge=hedge)
        except ValueError:
            events.emit(
                {
                    "type": "end",
                    "ts": time.time(),
                    "error": f"no snapshots collected ({stats.last_error})",
                }
            )
            return None, stats
    result.extra.update(
        mode="paper",
        venue=feed.venue.name,
        underlying=feed.underlying,
        product=feed.product.name,
        feed=asdict(stats),
    )
    result.extra.update(accounting_for(feed.venue.name))
    result.save(out_dir)
    return result, stats
