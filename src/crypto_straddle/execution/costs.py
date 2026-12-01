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
