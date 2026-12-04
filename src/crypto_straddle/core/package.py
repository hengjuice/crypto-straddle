"""A package is what a strategy trades: one or more legs bought or sold together.

A strangle is +1 call +1 put; a straddle is the same at one strike; a call spread
would be +1 call -1 call. One package "contract" means ``ratio`` units of every leg.
Prices below are per package contract.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from crypto_straddle.core.instruments import Instrument, Option, instrument_from_record
from crypto_straddle.core.quotes import Quote


@dataclass(frozen=True, slots=True)
class Leg:
    instrument: Instrument
    quote: Quote
    ratio: float = 1.0  # units per package contract; negative = sold when the package is bought

    def fill_price(self, buying_package: bool) -> float:
        """Price paid (or received) per unit of this leg when the package is bought (or sold)."""
        buying_leg = (self.ratio > 0) == buying_package
        return self.quote.ask if buying_leg else self.quote.bid

    def available_packages(self, buying_package: bool) -> float:
        buying_leg = (self.ratio > 0) == buying_package
        size = self.quote.ask_size if buying_leg else self.quote.bid_size
        return size / abs(self.ratio)


@dataclass(frozen=True, slots=True)
class Package:
    kind: str  # "strangle", "straddle", ...
    legs: tuple[Leg, ...]

    @property
    def id(self) -> str:
        parts = [
            leg.instrument.name if leg.ratio == 1 else f"{leg.ratio:+g}x{leg.instrument.name}"
            for leg in self.legs
        ]
        return f"{self.kind}:{'|'.join(parts)}"

    def price(self, buying: bool) -> float:
        """Net cost to buy one package (buying=True) or proceeds from selling one."""
        return sum(leg.ratio * leg.fill_price(buying) for leg in self.legs)

    @property
    def ask(self) -> float:
        return self.price(buying=True)

    @property
    def bid(self) -> float:
        return self.price(buying=False)

    @property
    def mid(self) -> float:
        return (self.bid + self.ask) / 2

    @property
    def spread_pct(self) -> float:
        mid = abs(self.mid)
        return (self.ask - self.bid) / mid if mid > 0 else math.inf

    @property
    def two_sided(self) -> bool:
        return all(leg.quote.two_sided for leg in self.legs)

    def available(self, buying: bool) -> float:
        """Most package contracts tradable at the top of book, limited by the thinnest leg."""
        return min(leg.available_packages(buying) for leg in self.legs)

    @property
    def expiry(self) -> int | None:
        expiries = [
            leg.instrument.expiry for leg in self.legs if isinstance(leg.instrument, Option)
        ]
        return min(expiries) if expiries else None

    @property
    def iv(self) -> float | None:
        """Average venue implied vol across the option legs, if the venue supplies it."""
        vols = [leg.quote.iv for leg in self.legs if leg.quote.iv is not None and leg.quote.iv > 0]
        return sum(vols) / len(vols) if vols else None

    @property
    def delta(self) -> float | None:
        if any(leg.quote.delta is None for leg in self.legs):
            return None
        return sum(leg.ratio * leg.quote.delta for leg in self.legs)  # type: ignore[operator]

    def leg(self, name: str) -> Leg:
        return next(leg for leg in self.legs if leg.instrument.name == name)

    def to_record(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "legs": [
                {
                    "ratio": leg.ratio,
                    "instrument": leg.instrument.to_record(),
                    "quote": leg.quote.to_record(),
                }
                for leg in self.legs
            ],
        }

    @classmethod
    def from_record(cls, record: dict[str, Any]) -> Package:
        legs = tuple(
            Leg(
                instrument_from_record(raw["instrument"]),
                Quote.from_record(raw["quote"]),
                float(raw["ratio"]),
            )
            for raw in record["legs"]
        )
        return cls(record["kind"], legs)
