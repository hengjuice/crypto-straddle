"""Transaction cost models. Each venue supplies its own."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


class CostModel(Protocol):
    def leg_fee(self, units: float, price: float, spot: float) -> float:
        """Fee for trading ``units`` of one leg at ``price`` when the underlying is at ``spot``."""
        ...


@dataclass(frozen=True, slots=True)
class NoCosts:
    def leg_fee(self, units: float, price: float, spot: float) -> float:
        return 0.0


@dataclass(frozen=True, slots=True)
class ProportionalCosts:
    """Simple fee as a fraction of traded premium; a reasonable default for unknown venues."""

    rate: float = 0.001

    def leg_fee(self, units: float, price: float, spot: float) -> float:
        return abs(units) * abs(price) * self.rate


@dataclass(frozen=True, slots=True)
class PerpFees:
    """Taker fee for a linear perpetual: ``base_fee`` per order plus ``taker_rate`` of notional."""

    taker_rate: float = 0.0005
    base_fee: float = 0.0

    def leg_fee(self, units: float, price: float, spot: float) -> float:
        if units == 0:
            return 0.0
        return self.base_fee + abs(units) * abs(price) * self.taker_rate
