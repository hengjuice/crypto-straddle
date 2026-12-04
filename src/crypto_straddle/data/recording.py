"""Snapshot recordings: one JSON object per line, appended as data arrives."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from types import TracebackType

from crypto_straddle.core import Snapshot


class RecordingWriter:
    """Appends snapshots and flushes after each one, so a crash loses nothing already seen."""

    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self._fh = path.open("a", encoding="utf-8")
        self.count = 0

    def write(self, snap: Snapshot) -> None:
        self._fh.write(json.dumps(snap.to_record()) + "\n")
        self._fh.flush()
        self.count += 1

    def close(self) -> None:
        self._fh.close()

    def __enter__(self) -> RecordingWriter:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()


def read_recording(path: Path) -> Iterator[Snapshot]:
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                yield Snapshot.from_record(json.loads(line))
