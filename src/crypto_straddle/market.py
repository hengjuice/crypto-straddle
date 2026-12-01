"""Market data types: option contracts, their quotes, and the strangle we trade."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

SECONDS_PER_YEAR = 365.0 * 24 * 3600


@dataclass(frozen=True, slots=True)
class OptionInstrument:
    name: str
    expiry: int  # unix seconds
    strike: float
    kind: str  # "C" or "P"
    active: bool = True


@dataclass(frozen=True, slots=True)
class OptionQuote:
    """Top of book for one option, plus the venue's own pricing where available."""

    name: str
    bid: float
    ask: float
    bid_size: float
    ask_size: float
    mark: float
    ts: float  # unix seconds, exchange time
    iv: float | None = None  # venue mark implied vol, annualized (0.6 = 60%)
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


@dataclass(frozen=True, slots=True)
class Strangle:
    """One OTM call above spot and one OTM put below spot, same expiry. One contract = one of each."""

    call: OptionInstrument
    put: OptionInstrument
    call_quote: OptionQuote
    put_quote: OptionQuote

    @property
    def id(self) -> str:
        return f"{self.call.name}|{self.put.name}"

    @property
    def expiry(self) -> int:
        return self.call.expiry

    @property
    def bid(self) -> float:
        return self.call_quote.bid + self.put_quote.bid

    @property
    def ask(self) -> float:
        return self.call_quote.ask + self.put_quote.ask

    @property
    def mid(self) -> float:
        return (self.bid + self.ask) / 2

    @property
    def mark(self) -> float:
        return self.call_quote.mark + self.put_quote.mark

    @property
    def spread_pct(self) -> float:
        return (self.ask - self.bid) / self.mid if self.mid > 0 else math.inf

    @property
    def buyable_size(self) -> float:
        return min(self.call_quote.ask_size, self.put_quote.ask_size)

    @property
    def sellable_size(self) -> float:
        return min(self.call_quote.bid_size, self.put_quote.bid_size)

    @property
    def iv(self) -> float | None:
        """Average of the two legs' venue implied vols, if the venue sent them."""
        vols = [q.iv for q in (self.call_quote, self.put_quote) if q.iv is not None and q.iv > 0]
        return sum(vols) / len(vols) if vols else None

    @property
    def delta(self) -> float | None:
        if self.call_quote.delta is None or self.put_quote.delta is None:
            return None
        return self.call_quote.delta + self.put_quote.delta


@dataclass(frozen=True, slots=True)
class Snapshot:
    """Everything a strategy sees at one moment."""

    ts: float  # unix seconds, local receive time
    spot: float
    strangle: Strangle

    @property
    def years_to_expiry(self) -> float:
        return max(0.0, self.strangle.expiry - self.ts) / SECONDS_PER_YEAR

    @property
    def hours_to_expiry(self) -> float:
        return max(0.0, self.strangle.expiry - self.ts) / 3600

    def to_record(self) -> dict[str, Any]:
        """Flat dict, used for JSON lines and Parquet."""
        record: dict[str, Any] = {"ts": self.ts, "spot": self.spot, "strangle_id": self.strangle.id, "expiry": self.strangle.expiry}
        for leg, inst, quote in (("call", self.strangle.call, self.strangle.call_quote), ("put", self.strangle.put, self.strangle.put_quote)):
            record[f"{leg}_name"] = inst.name
            record[f"{leg}_strike"] = inst.strike
            record[f"{leg}_bid"] = quote.bid
            record[f"{leg}_ask"] = quote.ask
            record[f"{leg}_bid_size"] = quote.bid_size
            record[f"{leg}_ask_size"] = quote.ask_size
            record[f"{leg}_mark"] = quote.mark
            record[f"{leg}_iv"] = quote.iv
            record[f"{leg}_delta"] = quote.delta
            record[f"{leg}_quote_ts"] = quote.ts
        return record

    @classmethod
    def from_record(cls, record: dict[str, Any]) -> Snapshot:
        legs = {}
        for leg, kind in (("call", "C"), ("put", "P")):
            inst = OptionInstrument(record[f"{leg}_name"], int(record["expiry"]), float(record[f"{leg}_strike"]), kind)
            quote = OptionQuote(
                name=record[f"{leg}_name"],
                bid=float(record[f"{leg}_bid"]),
                ask=float(record[f"{leg}_ask"]),
                bid_size=float(record[f"{leg}_bid_size"]),
                ask_size=float(record[f"{leg}_ask_size"]),
                mark=float(record[f"{leg}_mark"]),
                ts=float(record[f"{leg}_quote_ts"]),
                iv=_optional_float(record.get(f"{leg}_iv")),
                delta=_optional_float(record.get(f"{leg}_delta")),
            )
            legs[leg] = (inst, quote)
        strangle = Strangle(legs["call"][0], legs["put"][0], legs["call"][1], legs["put"][1])
        return cls(ts=float(record["ts"]), spot=float(record["spot"]), strangle=strangle)


def _optional_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None
