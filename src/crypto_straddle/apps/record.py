"""Record live snapshots for later backtesting."""

from __future__ import annotations

from pathlib import Path

from crypto_straddle.data import LiveFeed, RecordingWriter, StreamStats, stream


def record(feed: LiveFeed, *, minutes: float, path: Path, interval: float = 1.0) -> StreamStats:
    stats = StreamStats()
    with RecordingWriter(path) as recorder:
        for _ in stream(
            feed, seconds=minutes * 60, interval=interval, recorder=recorder, stats=stats
        ):
            pass
    return stats
