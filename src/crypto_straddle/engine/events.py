"""A per-step event log, written while a run is in progress.

The dashboard follows this file to show runs live, and replays it for finished runs.
Each line is one JSON object with a ``type``: ``start``, ``tick``, ``fill``, ``hedge_fill``
(delta-hedged runs only) or ``end``.
"""

from __future__ import annotations

import json
import math
from dataclasses import asdict
from pathlib import Path
from types import TracebackType
from typing import Any, Protocol

from crypto_straddle.core import Snapshot
from crypto_straddle.execution import Fill, HedgeFill

EVENTS_FILE = "events.jsonl"


class EventSink(Protocol):
    def emit(self, event: dict[str, Any]) -> None: ...


class EventLog:
    """Appends events as JSON lines and flushes each one, so readers see them immediately."""

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self._fh = path.open("w", encoding="utf-8")

    def emit(self, event: dict[str, Any]) -> None:
        self._fh.write(json.dumps(event, default=_json_default) + "\n")
        self._fh.flush()

    def close(self) -> None:
        self._fh.close()

    def __enter__(self) -> EventLog:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()


def _json_default(value: Any) -> Any:
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return str(value)


def _clean(value: float | None) -> float | None:
    return value if value is not None and math.isfinite(value) else None


def tick_event(
    snap: Snapshot, *, position: float, equity: float, decision: Any, realized_vol: float | None
) -> dict[str, Any]:
    package = snap.package
    return {
        "type": "tick",
        "ts": snap.ts,
        "spot": snap.spot,
        "package_id": package.id,
        "bid": package.bid,
        "ask": package.ask,
        "mid": package.mid,
        "iv": _clean(package.iv),
        "rv": _clean(realized_vol),
        "hours_to_expiry": snap.hours_to_expiry,
        "position": position,
        "equity": equity,
        "decision": {
            "side": getattr(decision.side, "value", str(decision.side)),
            "size": decision.size,
        },
        "legs": [
            {
                "name": leg.instrument.name,
                "ratio": leg.ratio,
                "bid": leg.quote.bid,
                "ask": leg.quote.ask,
                "bid_size": leg.quote.bid_size,
                "ask_size": leg.quote.ask_size,
                "iv": _clean(leg.quote.iv),
                "delta": _clean(leg.quote.delta),
            }
            for leg in package.legs
        ],
    }


def fill_event(fill: Fill) -> dict[str, Any]:
    return {"type": "fill", **asdict(fill)}


def hedge_fill_event(fill: HedgeFill) -> dict[str, Any]:
    return {"type": "hedge_fill", **asdict(fill)}
