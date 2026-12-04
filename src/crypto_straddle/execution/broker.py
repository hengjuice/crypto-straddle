"""Paper broker: turns decisions into fills against real top-of-book quotes.

Works for any :class:`~crypto_straddle.core.Package`, whatever its legs.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from crypto_straddle.core import Package, Snapshot
from crypto_straddle.execution.costs import CostModel, NoCosts
from crypto_straddle.strategies.interface import Decision, Side

_TINY = 1e-9


@dataclass(frozen=True)
class BrokerConfig:
    capital: float = 10_000.0
    short_collateral: float = 1.5  # equity needed per $ of short premium
    rebalance_band: float = 0.2  # skip same-side resizes smaller than this share of the position
    cap_to_visible_size: bool = True
    min_trade_contracts: float = 0.001
    slippage_bps: float = 0.0
    costs: CostModel = field(default_factory=NoCosts)


@dataclass(frozen=True, slots=True)
class Fill:
    ts: float
    package_id: str
    contracts: float  # + bought, - sold
    price: float  # per package contract, after slippage
    fees: float
    reason: str  # "signal" | "roll" | "close"


@dataclass
class BrokerStats:
    rolls: int = 0
    skipped_by_band: int = 0
    capped_by_size: int = 0
    forced_beyond_visible: int = 0
    unquoted: int = 0


class PaperBroker:
    def __init__(self, config: BrokerConfig = BrokerConfig()) -> None:
        self.config = config
        self.cash = config.capital
        self.position = 0.0  # package contracts, negative when short
        self.held: Package | None = None  # latest quotes for the package we hold
        self.fills: list[Fill] = []
        self.stats = BrokerStats()
        self.fees_paid = 0.0

    # --- valuation -----------------------------------------------------------

    def equity(self, snap: Snapshot) -> float:
        """Exit value: longs at the package bid, shorts at the package ask, of the package actually held."""
        if abs(self.position) < _TINY:
            return self.cash
        quotes = snap.package if self.held is None or self.held.id == snap.package.id else self.held
        return self.cash + self.position * quotes.price(buying=self.position < 0)

    # --- order flow ----------------------------------------------------------

    def sync(self, snap: Snapshot) -> list[Fill]:
        """Track the held package; close it if the product has moved to a different one.

        Once a different package is selected we stop receiving its quotes, so it is closed
        at its last known quotes instead of being revalued at unrelated prices.
        """
        if abs(self.position) < _TINY:
            self.position, self.held = 0.0, None
            return []
        assert self.held is not None
        if snap.package.id == self.held.id:
            self.held = snap.package
            return []
        self.stats.rolls += 1
        return [self._close(snap, self.held, reason="roll")]

    def rebalance(self, snap: Snapshot, decision: Decision) -> list[Fill]:
        fills = self.sync(snap)
        package = snap.package
        if not package.two_sided:
            self.stats.unquoted += 1
            return fills
        target = self.target_contracts(snap, decision)
        delta = target - self.position
        if abs(delta) < self.config.min_trade_contracts:
            return fills
        if self._inside_band(target):
            self.stats.skipped_by_band += 1
            return fills
        if self.config.cap_to_visible_size:
            visible = package.available(buying=delta > 0)
            if abs(delta) > visible:
                self.stats.capped_by_size += 1
                delta = math.copysign(visible, delta)
        if abs(delta) < self.config.min_trade_contracts:
            return fills
        fills.append(self._execute(snap, package, delta, reason="signal"))
        return fills

    def close_all(self, snap: Snapshot) -> list[Fill]:
        """End-of-run exit. Never capped: a run must finish flat."""
        fills = self.sync(snap)
        if abs(self.position) >= _TINY:
            fills.append(self._close(snap, self.held or snap.package, reason="close"))
        return fills

    def target_contracts(self, snap: Snapshot, decision: Decision) -> float:
        size = min(max(decision.size, 0.0), 1.0)
        if decision.side is Side.FLAT or size == 0.0:
            return 0.0
        package = snap.package
        equity = max(self.equity(snap), 0.0)
        if decision.side is Side.LONG:
            budget = min(size * self.config.capital, equity)
            cost = package.ask * (1 + self.config.slippage_bps / 1e4) + self._variable_fees(
                package, snap.spot, buying=True
            )
            return budget / cost if cost > 0 else 0.0
        notional = min(size * self.config.capital, equity / self.config.short_collateral)
        return -notional / package.ask if package.ask > 0 else 0.0

    # --- internals -----------------------------------------------------------

    def _inside_band(self, target: float) -> bool:
        band, current = self.config.rebalance_band, self.position
        if band <= 0 or abs(current) < _TINY or abs(target) < _TINY:
            return False
        if (current > 0) != (target > 0):
            return False
        return abs(target - current) <= band * abs(current)

    def _variable_fees(self, package: Package, spot: float, *, buying: bool) -> float:
        """Fees for one package contract, excluding fixed per-order fees (used for sizing)."""
        per_one = sum(
            self.config.costs.leg_fee(abs(leg.ratio), leg.fill_price(buying), spot)
            for leg in package.legs
        )
        per_zero = sum(
            self.config.costs.leg_fee(1e-12, leg.fill_price(buying), spot) for leg in package.legs
        )
        return max(0.0, per_one - per_zero)

    def _close(self, snap: Snapshot, package: Package, *, reason: str) -> Fill:
        delta = -self.position
        if abs(delta) > package.available(buying=delta > 0):
            self.stats.forced_beyond_visible += 1
        return self._execute(snap, package, delta, reason=reason)

    def _execute(self, snap: Snapshot, package: Package, contracts: float, *, reason: str) -> Fill:
        buying = contracts > 0
        slip = self.config.slippage_bps / 1e4
        qty = abs(contracts)
        price = 0.0
        fees = 0.0
        for leg in package.legs:
            leg_price = leg.fill_price(buying)
            buying_leg = (leg.ratio > 0) == buying
            leg_price *= (1 + slip) if buying_leg else (1 - slip)
            price += leg.ratio * leg_price
            fees += self.config.costs.leg_fee(qty * abs(leg.ratio), leg_price, snap.spot)
        self.cash -= contracts * price + fees
        self.fees_paid += fees
        self.position += contracts
        if abs(self.position) < _TINY:
            self.position, self.held = 0.0, None
        else:
            self.held = package
        fill = Fill(snap.ts, package.id, contracts, price, fees, reason)
        self.fills.append(fill)
        return fill
