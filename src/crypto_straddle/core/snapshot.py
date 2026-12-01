"""A snapshot is everything a strategy sees at one moment."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from crypto_straddle.core.package import Package

SECONDS_PER_YEAR = 365.0 * 24 * 3600
RECORD_VERSION = 2


@dataclass(frozen=True, slots=True)
class Snapshot:
    ts: float  # unix seconds, local receive time
    venue: str
    underlying: str
    spot: float
    package: Package

    @property
    def seconds_to_expiry(self) -> float | None:
        expiry = self.package.expiry
        return None if expiry is None else max(0.0, expiry - self.ts)

    @property
    def hours_to_expiry(self) -> float | None:
        seconds = self.seconds_to_expiry
        return None if seconds is None else seconds / 3600

    @property
    def years_to_expiry(self) -> float | None:
        seconds = self.seconds_to_expiry
        return None if seconds is None else seconds / SECONDS_PER_YEAR

    def to_record(self) -> dict[str, Any]:
        return {
            "v": RECORD_VERSION,
            "ts": self.ts,
            "venue": self.venue,
            "underlying": self.underlying,
            "spot": self.spot,
            "package": self.package.to_record(),
        }

    @classmethod
    def from_record(cls, record: dict[str, Any]) -> Snapshot:
        if record.get("v") != RECORD_VERSION:
            raise ValueError(f"unsupported snapshot record version {record.get('v')!r}")
        return cls(
            ts=float(record["ts"]),
            venue=record["venue"],
            underlying=record["underlying"],
            spot=float(record["spot"]),
            package=Package.from_record(record["package"]),
        )
