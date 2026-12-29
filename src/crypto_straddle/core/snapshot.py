"""A snapshot is everything a strategy sees at one moment."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

from crypto_straddle.core.package import Package
from crypto_straddle.core.quotes import Quote

SECONDS_PER_YEAR = 365.0 * 24 * 3600
RECORD_VERSION = 3
READABLE_VERSIONS = (2, 3)  # version 2 has no ``quotes``: only the selected package was saved


@dataclass(frozen=True, slots=True)
class Snapshot:
    ts: float  # unix seconds, local receive time
    venue: str
    underlying: str
    spot: float
    package: Package
    # Quotes for other instruments, so a position in an earlier package can still be marked
    # and traded. None means the source does not supply them (version 2 recordings).
    quotes: tuple[Quote, ...] | None = None

    def requote(self, package: Package) -> Package | None:
        """``package`` at this snapshot's quotes, or None if any of its legs is not quoted here."""
        quotes = {q.name: q for q in self.quotes or ()}
        quotes.update((leg.instrument.name, leg.quote) for leg in self.package.legs)
        if any(leg.instrument.name not in quotes for leg in package.legs):
            return None
        legs = tuple(replace(leg, quote=quotes[leg.instrument.name]) for leg in package.legs)
        return replace(package, legs=legs)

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
        record = {
            "v": RECORD_VERSION if self.quotes is not None else 2,
            "ts": self.ts,
            "venue": self.venue,
            "underlying": self.underlying,
            "spot": self.spot,
            "package": self.package.to_record(),
        }
        if self.quotes is not None:
            record["quotes"] = [q.to_record() for q in self.quotes]
        return record

    @classmethod
    def from_record(cls, record: dict[str, Any]) -> Snapshot:
        if record.get("v") not in READABLE_VERSIONS:
            raise ValueError(f"unsupported snapshot record version {record.get('v')!r}")
        quotes = record.get("quotes")
        return cls(
            ts=float(record["ts"]),
            venue=record["venue"],
            underlying=record["underlying"],
            spot=float(record["spot"]),
            package=Package.from_record(record["package"]),
            quotes=None if quotes is None else tuple(Quote.from_record(q) for q in quotes),
        )
