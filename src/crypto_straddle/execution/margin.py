"""Exchange contract rules: order-size steps, short-option margin and liquidation fees.

Each venue supplies its own rules (see ``venues/__init__.py``). Without rules the broker
trades fractional units and sizes shorts with ``BrokerConfig.short_collateral`` only.
"""

from __future__ import annotations

import math
from fractions import Fraction
from typing import Protocol

from crypto_straddle.core import Option, Package

_ROUNDING = 1e-9  # keeps 0.03 / 0.01 = 2.9999999999999996 from losing a whole lot


class ContractRules(Protocol):
    """All margins are per unit of the underlying, for a *short* option."""

    def lot(self, underlying: str) -> float:
        """Smallest order, also used as the order-size step."""
        ...

    def initial_margin(self, option: Option, spot: float, mark: float) -> float: ...

    def maintenance_margin(self, option: Option, spot: float, mark: float) -> float: ...

    def liquidation_fee(self, units: float, price: float, spot: float) -> float:
        """Charged on liquidation trades, on top of the ordinary trading fee."""
        ...


def package_lot(rules: ContractRules, package: Package) -> float:
    """Smallest package quantity that makes every leg a whole number of lots."""
    ratios = [Fraction(abs(leg.ratio)).limit_denominator(1000) for leg in package.legs]
    steps = Fraction(
        math.lcm(*(r.denominator for r in ratios)), math.gcd(*(r.numerator for r in ratios))
    )
    return float(steps) * rules.lot(package.legs[0].instrument.underlying)


def floor_to_lot(quantity: float, lot: float) -> float:
    """Round toward zero to a whole number of lots, keeping the sign."""
    return math.copysign(math.floor(abs(quantity) / lot + _ROUNDING) * lot, quantity)


def ceil_to_lot(quantity: float, lot: float) -> float:
    return math.ceil(quantity / lot - _ROUNDING) * lot


def package_margin(
    rules: ContractRules, package: Package, spot: float, *, short: bool, initial: bool
) -> float:
    """Margin for one package contract held short (or long): the sum over its sold options.

    Legs are margined separately with no offset between them. Bought options need none,
    because their premium has already left the cash balance.
    """
    per_unit = rules.initial_margin if initial else rules.maintenance_margin
    total = 0.0
    for leg in package.legs:
        sold = (leg.ratio < 0) != short
        if sold and isinstance(leg.instrument, Option):
            mark = leg.quote.mark if leg.quote.mark > 0 else leg.quote.mid
            total += abs(leg.ratio) * per_unit(leg.instrument, spot, mark)
    return total
