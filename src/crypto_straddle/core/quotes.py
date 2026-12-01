"""Top-of-book quotes."""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class Quote:
    name: str
    bid: float
    ask: float
    bid_size: float
    ask_size: float
    mark: float
    ts: float  # unix seconds, exchange time
    iv: float | None = None  # venue implied vol, annualized (0.6 = 60%), options only
    delta: float | None = None

    @property
    def mid(self) -> float:
        if self.bid > 0 and self.ask > 0:
            return (self.bid + self.ask) / 2
        return self.mark

    @property
    def two_sided(self) -> bool:
        return self.bid > 0 and self.ask >= self.bid

    @property
    def spread_pct(self) -> float:
        mid = self.mid
        return (self.ask - self.bid) / mid if mid > 0 else math.inf

    def to_record(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_record(cls, record: dict[str, Any]) -> Quote:
        return cls(
            name=record["name"],
            bid=float(record["bid"]),
            ask=float(record["ask"]),
            bid_size=float(record["bid_size"]),
            ask_size=float(record["ask_size"]),
            mark=float(record["mark"]),
            ts=float(record["ts"]),
            iv=optional_float(record.get("iv")),
            delta=optional_float(record.get("delta")),
        )


def optional_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None
