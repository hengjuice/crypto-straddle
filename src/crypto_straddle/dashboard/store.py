"""Reads run folders (``runs/<name>/events.jsonl``) for the dashboard.

Summaries are built incrementally: each poll only parses the bytes appended since the
last one, so following a live run stays cheap however long it gets.
"""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from crypto_straddle.engine import EVENTS_FILE

LIVE_IF_UPDATED_WITHIN = 15.0  # seconds
MAX_CHUNK_BYTES = 4 * 1024 * 1024


@dataclass
class RunSummary:
    name: str
    mode: str = "?"
    strategy: str = "?"
    venue: str = "?"
    underlying: str = "?"
    product: str = "?"
    capital: float = 0.0
    status: str = "stopped"  # live | finished | stopped
    started: float | None = None
    last_ts: float | None = None
    ticks: int = 0
    trades: int = 0
    fees: float = 0.0
    equity: float | None = None
    pnl: float | None = None
    return_pct: float | None = None
    max_drawdown_pct: float = 0.0
    position: float = 0.0
    error: str | None = None
    # parsing state, not sent to the browser
    _offset: int = field(default=0, repr=False)
    _peak: float | None = field(default=None, repr=False)
    _ended: bool = field(default=False, repr=False)

    def public(self) -> dict[str, Any]:
        return {k: v for k, v in asdict(self).items() if not k.startswith("_")}

    def apply(self, event: dict[str, Any]) -> None:
        kind = event.get("type")
        if kind == "start":
            for key in ("mode", "strategy", "venue", "underlying", "product"):
                setattr(self, key, str(event.get(key, "?")))
            self.capital = float(event.get("capital") or 0.0)
            self.started = event.get("ts")
        elif kind == "tick":
            self.ticks += 1
            self.last_ts = event["ts"]
            self.position = event.get("position", 0.0)
            self._set_equity(event.get("equity"))
        elif kind == "fill":
            self.trades += 1
            self.fees += float(event.get("fees") or 0.0)
        elif kind == "end":
            self._ended = True
            self.position = 0.0
            if "error" in event:
                self.error = str(event["error"])
            else:
                self._set_equity(event.get("equity"))

    def _set_equity(self, equity: float | None) -> None:
        if equity is None:
            return
        self.equity = equity
        if self.capital:
            self.pnl = equity - self.capital
            self.return_pct = self.pnl / self.capital * 100
        self._peak = equity if self._peak is None else max(self._peak, equity)
        if self._peak > 0:
            self.max_drawdown_pct = max(
                self.max_drawdown_pct, (self._peak - equity) / self._peak * 100
            )


class RunStore:
    def __init__(self, root: Path) -> None:
        self.root = root
        self._summaries: dict[str, RunSummary] = {}

    def run_path(self, name: str) -> Path | None:
        """The events file for a run, or None if the name is not a run directly under root."""
        if not name or "/" in name or "\\" in name or name in {".", ".."}:
            return None
        folder = (self.root / name).resolve()
        if folder.parent != self.root.resolve():
            return None
        path = folder / EVENTS_FILE
        return path if path.is_file() else None

    def list_runs(self) -> list[dict[str, Any]]:
        runs = []
        if self.root.is_dir():
            for folder in self.root.iterdir():
                path = folder / EVENTS_FILE
                if folder.is_dir() and path.is_file():
                    runs.append(self._summarize(folder.name, path).public())
        runs.sort(key=lambda r: r["started"] or 0, reverse=True)
        return runs

    def read_events(self, name: str, offset: int = 0) -> dict[str, Any] | None:
        path = self.run_path(name)
        if path is None:
            return None
        events, next_offset = _read_lines(path, offset)
        summary = self._summarize(name, path)
        return {
            "events": events,
            "next": next_offset,
            "status": summary.status,
            "summary": summary.public(),
        }

    def _summarize(self, name: str, path: Path) -> RunSummary:
        summary = self._summaries.get(name)
        size = path.stat().st_size
        if summary is None or size < summary._offset:  # new run, or file was rewritten
            summary = RunSummary(name=name)
            self._summaries[name] = summary
        while summary._offset < size:
            events, summary._offset = _read_lines(path, summary._offset)
            if not events:
                break
            for event in events:
                summary.apply(event)
        if summary._ended:
            summary.status = "finished"
        elif time.time() - path.stat().st_mtime <= LIVE_IF_UPDATED_WITHIN:
            summary.status = "live"
        else:
            summary.status = "stopped"
        return summary


def _read_lines(path: Path, offset: int) -> tuple[list[dict[str, Any]], int]:
    """Complete JSON lines from ``offset`` on. A partly written last line is left for next time."""
    with path.open("rb") as fh:
        fh.seek(offset)
        chunk = fh.read(MAX_CHUNK_BYTES)
    end = chunk.rfind(b"\n")
    if end < 0:
        return [], offset
    events = []
    for line in chunk[: end + 1].splitlines():
        if line.strip():
            try:
                events.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return events, offset + end + 1
