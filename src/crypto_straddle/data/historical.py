"""Historical snapshot sources for backtesting.

A source is anything iterable that yields :class:`Snapshot` objects in time order.
:class:`RecordingSource` reads this project's own recordings. To backtest on vendor
data (e.g. Tardis or Databento), write a class that converts their files into
Snapshots and yields them the same way; the engine does not care where they came from.
"""

from __future__ import annotations

import heapq
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from crypto_straddle.core import Snapshot
from crypto_straddle.data.recording import read_recording


class SnapshotSource(Protocol):
    def __iter__(self) -> Iterator[Snapshot]: ...


@dataclass
class RecordingSource:
    """One or more recordings (files or folders of ``*.jsonl``), merged in time order.

    ``start``/``end`` (unix seconds) restrict the window, e.g. for walk-forward splits.
    """

    paths: Iterable[Path]
    start: float | None = None
    end: float | None = None

    def files(self) -> list[Path]:
        found: list[Path] = []
        for path in self.paths:
            path = Path(path)
            if path.is_dir():
                found.extend(sorted(path.rglob("*.jsonl")))
            elif path.exists():
                found.append(path)
            else:
                raise FileNotFoundError(path)
        if not found:
            raise FileNotFoundError(f"no recordings found in {list(self.paths)}")
        return found

    def __iter__(self) -> Iterator[Snapshot]:
        streams = [read_recording(path) for path in self.files()]
        last_ts = float("-inf")
        identity = None
        for snap in heapq.merge(*streams, key=lambda s: s.ts):
            current = (snap.venue, snap.underlying, snap.package.kind)
            if identity is not None and current != identity:
                raise ValueError("one backtest must use one venue, underlying and product kind")
            identity = current
            if snap.ts <= last_ts:  # overlapping recordings: keep the first copy of each moment
                continue
            if self.start is not None and snap.ts < self.start:
                continue
            if self.end is not None and snap.ts > self.end:
                break
            last_ts = snap.ts
            yield snap
