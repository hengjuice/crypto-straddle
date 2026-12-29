"""Tradable contracts. Venue-agnostic: every venue adapter converts into these types."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class Instrument:
    name: str  # the venue's own symbol
    underlying: str  # e.g. "BTC"

    type = "instrument"

    def to_record(self) -> dict[str, Any]:
        return {"type": self.type, "name": self.name, "underlying": self.underlying}


@dataclass(frozen=True, slots=True)
class Option(Instrument):
    expiry: int  # unix seconds
    strike: float
    right: str  # "C" call or "P" put
    active: bool = True

    type = "option"

    @property
    def is_call(self) -> bool:
        return self.right == "C"

    def to_record(self) -> dict[str, Any]:
        return {
            **Instrument.to_record(self),
            "expiry": self.expiry,
            "strike": self.strike,
            "right": self.right,
        }


@dataclass(frozen=True, slots=True)
class Perpetual(Instrument):
    """Perpetual future. Hedges use :class:`~crypto_straddle.core.PerpQuote`; no product trades it."""

    type = "perpetual"


INSTRUMENT_TYPES: dict[str, type[Instrument]] = {"option": Option, "perpetual": Perpetual}


def instrument_from_record(record: dict[str, Any]) -> Instrument:
    kind = record.get("type")
    if kind == "option":
        return Option(
            record["name"],
            record["underlying"],
            int(record["expiry"]),
            float(record["strike"]),
            record["right"],
        )
    if kind == "perpetual":
        return Perpetual(record["name"], record["underlying"])
    raise ValueError(f"unknown instrument type {kind!r}")
