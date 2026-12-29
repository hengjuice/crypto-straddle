"""Market data for the perpetual future used to hedge delta."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from crypto_straddle.core.quotes import Quote, optional_float


@dataclass(frozen=True, slots=True)
class PerpQuote:
    """Top of book plus funding for a linear perpetual (sizes in coins, prices in dollars)."""

    quote: Quote
    # Fraction of notional per HOUR; positive = longs pay shorts. None if the venue gave none.
    funding_rate: float | None = None

    def to_record(self) -> dict[str, Any]:
        return {"quote": self.quote.to_record(), "funding_rate": self.funding_rate}

    @classmethod
    def from_record(cls, record: dict[str, Any]) -> PerpQuote:
        return cls(Quote.from_record(record["quote"]), optional_float(record.get("funding_rate")))
