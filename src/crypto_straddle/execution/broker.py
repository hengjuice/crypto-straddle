"""Paper broker: turns decisions into fills against real top-of-book quotes.

Works for any :class:`~crypto_straddle.core.Package`, whatever its legs.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace

from crypto_straddle.core import Option, Package, Snapshot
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
    reason: str  # "signal" | "roll" | "expiry" | "close"


@dataclass
class BrokerStats:
    rolls: int = 0  # closed because the data has no quotes for the held package
    expired: int = 0
    skipped_by_band: int = 0
    capped_by_size: int = 0
    forced_beyond_visible: int = 0
    unquoted: int = 0  # steps that could not trade for lack of quotes


class PaperBroker:
    def __init__(self, config: BrokerConfig = BrokerConfig()) -> None:
        self.config = config
        self.cash = config.capital
        self.position = 0.0  # package contracts, negative when short
        self.held: Package | None = None  # latest quotes for the package we hold
        self._quoted = False  # whether the latest snapshot quoted it
        self._last_spot: tuple[float, float] | None = None  # (ts, spot)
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

    def view(self, snap: Snapshot) -> Snapshot:
        """``snap`` with the held package in place of the selected one while a position is open."""
        return snap if self.held is None else replace(snap, package=self.held)

    def sync(self, snap: Snapshot) -> list[Fill]:
        """Update the held package's quotes, or settle it at expiry.

        A position keeps its strikes when the product selects others. If its quotes are missing
        for a moment, the last known ones are kept. Only a source that never supplies them
        (``snap.quotes is None``) forces a close, at those last known quotes.
        """
        before, self._last_spot = self._last_spot, (snap.ts, snap.spot)
        if abs(self.position) < _TINY:
            self.position, self.held = 0.0, None
            return []
        assert self.held is not None
        expiry = self.held.expiry
        if expiry is not None and snap.ts >= expiry:
            seen = [self._last_spot] if before is None else [before, self._last_spot]
            _, spot = min(seen, key=lambda point: abs(point[0] - expiry))
            return [self._settle(snap, self.held, spot)]
        fresh = snap.requote(self.held)
        if fresh is None and snap.quotes is None:
            self.stats.rolls += 1
            return [self._close(snap, self.held, reason="roll")]
        self._quoted = fresh is not None and self._can_value(fresh)
        if fresh is not None and self._quoted:
            self.held = fresh
        return []

    def rebalance(self, snap: Snapshot, decision: Decision) -> list[Fill]:
        fills = self.sync(snap)
        if self.held is not None:
            if not self._quoted:
                self.stats.unquoted += 1
                return fills
            if self.held.id != snap.package.id and self._reverses(decision):
                # The opposite side is a new position, so it belongs in the current selection.
                fills += self._trade(self.view(snap), Decision.flat())
                if self.held is not None:
                    return fills
        return fills + self._trade(self.view(snap), decision)

    def _trade(self, snap: Snapshot, decision: Decision) -> list[Fill]:
        """Move the position towards ``decision`` in ``snap.package``."""
        package = snap.package
        if not package.two_sided:
            self.stats.unquoted += 1
            return []
        target = self.target_contracts(snap, decision)
        delta = target - self.position
        # A remainder below the minimum may still be closed, or it would pin the old strikes.
        closing = target == 0.0 and abs(self.position) >= _TINY
        if abs(delta) < self.config.min_trade_contracts and not closing:
            return []
        if self._inside_band(target):
            self.stats.skipped_by_band += 1
            return []
        if self.config.cap_to_visible_size:
            visible = package.available(buying=delta > 0)
            if abs(delta) > visible:
                self.stats.capped_by_size += 1
                delta = math.copysign(visible, delta)
        if abs(delta) < (_TINY if closing else self.config.min_trade_contracts):
            return []
        return [self._execute(snap, package, delta, reason="signal")]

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

    def _reverses(self, decision: Decision) -> bool:
        if decision.size <= 0:
            return False
        return decision.side is (Side.SHORT if self.position > 0 else Side.LONG)

    def _can_value(self, package: Package) -> bool:
        """Whether the exit side is quoted. No bid is a real value of zero; no ask is no quote."""
        buying = self.position < 0
        return all(
            leg.quote.ask > 0 or ((leg.ratio > 0) != buying and leg.quote.bid > 0)
            for leg in package.legs
        )

    def _settle(self, snap: Snapshot, package: Package, spot: float) -> Fill:
        """Cash settlement at intrinsic value, without a delivery fee. Assumes one expiry."""
        value = 0.0
        for leg in package.legs:
            option = leg.instrument
            if isinstance(option, Option):
                move = spot - option.strike if option.is_call else option.strike - spot
                value += leg.ratio * max(0.0, move)
        contracts = -self.position
        self.cash -= contracts * value
        self.position, self.held = 0.0, None
        self.stats.expired += 1
        fill = Fill(snap.ts, package.id, contracts, value, 0.0, "expiry")
        self.fills.append(fill)
        return fill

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
            self.held, self._quoted = package, True
        fill = Fill(snap.ts, package.id, contracts, price, fees, reason)
        self.fills.append(fill)
        return fill
