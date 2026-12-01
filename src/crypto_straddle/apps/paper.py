"""Paper-trade a strategy on live data, recording everything it sees."""

from __future__ import annotations

from dataclasses import asdict, replace
from pathlib import Path

from crypto_straddle.data import LiveFeed, RecordingWriter, StreamStats, stream
from crypto_straddle.engine import RunResult, run
from crypto_straddle.execution import BrokerConfig
from crypto_straddle.strategies import Strategy


def paper_trade(
    feed: LiveFeed,
    strategy: Strategy,
    *,
    minutes: float,
    out_dir: Path,
    interval: float = 1.0,
    config: BrokerConfig | None = None,
) -> tuple[RunResult | None, StreamStats]:
    """Trade live for ``minutes``, saving snapshots to ``out_dir/snapshots.jsonl`` as they arrive.

    The recording can be replayed later with the backtester to reproduce the run exactly.
    Returns ``(None, stats)`` if no snapshot was collected at all.
    """
    config = replace(config or BrokerConfig(), costs=feed.venue.costs())
    stats = StreamStats()
    with RecordingWriter(out_dir / "snapshots.jsonl") as recorder:
        snapshots = stream(feed, seconds=minutes * 60, interval=interval, recorder=recorder, stats=stats)
        try:
            result = run(snapshots, strategy, config)
        except ValueError:
            return None, stats
    result.extra.update(venue=feed.venue.name, underlying=feed.underlying, product=feed.product.name, feed=asdict(stats))
    result.save(out_dir)
    return result, stats
