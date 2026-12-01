"""Paper broker: turns decisions into fills against real top-of-book quotes."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from crypto_straddle.market import Snapshot, Strangle
from crypto_straddle.strategy import Decision, Side

_TINY = 1e-9


@dataclass(frozen=True, slots=True)
class CostModel:
    """Per-leg fees modelled on Derive's published option fee fields.

    fee = base_fee + contracts * min(taker_rate * spot, price_cap * option_price)

    The defaults match values Derive returned for BTC options (taker 0.03%, cap 12.5%,
    $0.50 base fee). Check the venue's current schedule before trusting results.
    """

    base_fee: float = 0.5
    taker_rate: float = 0.0003
    price_cap: float = 0.125
    slippage_bps: float = 0.0

    def leg_fee(self, contracts: float, price: float, spot: float) -> float:
        if contracts <= 0:
            return 0.0
        return self.base_fee + contracts * min(self.taker_rate * spot, self.price_cap * price)


@dataclass(frozen=True, slots=True)
class BrokerConfig:
    capital: float = 10_000.0
    short_collateral: float = 1.5  # equity needed per $ of short premium notional
    rebalance_band: float = 0.2  # skip same-side resizes smaller than this share of the position
    cap_to_visible_size: bool = True
    min_trade_contracts: float = 0.001
    costs: CostModel = CostModel()


@dataclass(frozen=True, slots=True)
class Fill:
    ts: float
    strangle_id: str
    contracts: float  # + bought, - sold
    price: float  # per strangle, both legs, after slippage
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
        self.position = 0.0  # strangle contracts, negative when short
        self.held: Strangle | None = None  # latest quotes for the strangle we hold
        self.fills: list[Fill] = []
        self.stats = BrokerStats()
        self.fees_paid = 0.0

    # --- valuation -----------------------------------------------------------

    def equity(self, snap: Snapshot) -> float:
        """Liquidation value: longs at the bid, shorts at the ask, of the strangle actually held."""
        if abs(self.position) < _TINY:
            return self.cash
        quotes = snap.strangle if self.held is None or self.held.id == snap.strangle.id else self.held
        price = quotes.bid if self.position > 0 else quotes.ask
        return self.cash + self.position * price

    # --- order flow ----------------------------------------------------------

    def sync(self, snap: Snapshot) -> list[Fill]:
        """Keep the held position's quotes current; close it if the trade target moved to new strikes.

        Once a different strangle is selected we no longer receive quotes for the old one,
        so it is closed at its last known quotes rather than revalued at unrelated prices.
        """
        if abs(self.position) < _TINY:
            self.position, self.held = 0.0, None
            return []
        assert self.held is not None
        if snap.strangle.id == self.held.id:
            self.held = snap.strangle
            return []
        self.stats.rolls += 1
        return [self._close(snap, self.held, reason="roll")]

    def rebalance(self, snap: Snapshot, decision: Decision) -> list[Fill]:
        fills = self.sync(snap)
        strangle = snap.strangle
        if not (strangle.call_quote.two_sided and strangle.put_quote.two_sided):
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
            visible = strangle.buyable_size if delta > 0 else strangle.sellable_size
            if abs(delta) > visible:
                self.stats.capped_by_size += 1
                delta = math.copysign(visible, delta)
        if abs(delta) < self.config.min_trade_contracts:
            return fills
        fills.append(self._execute(snap.ts, strangle, delta, snap.spot, reason="signal"))
        return fills

    def close_all(self, snap: Snapshot) -> list[Fill]:
        """End-of-run exit. Never capped: a run must finish flat."""
        fills = self.sync(snap)
        if abs(self.position) >= _TINY:
            fills.append(self._close(snap, self.held or snap.strangle, reason="close"))
        return fills

    def target_contracts(self, snap: Snapshot, decision: Decision) -> float:
        size = min(max(decision.size, 0.0), 1.0)
        if decision.side is Side.FLAT or size == 0.0:
            return 0.0
        strangle = snap.strangle
        equity = max(self.equity(snap), 0.0)
        if decision.side is Side.LONG:
            budget = min(size * self.config.capital, equity)
            cost = strangle.ask * (1 + self.config.costs.slippage_bps / 1e4) + self._variable_fee_per_contract(strangle, snap.spot, buying=True)
            return budget / cost if cost > 0 else 0.0
        notional = min(size * self.config.capital, equity / self.config.short_collateral)
        return -notional / strangle.ask if strangle.ask > 0 else 0.0

    # --- internals -----------------------------------------------------------

    def _inside_band(self, target: float) -> bool:
        band, current = self.config.rebalance_band, self.position
        if band <= 0 or abs(current) < _TINY or abs(target) < _TINY:
            return False
        if (current > 0) != (target > 0):
            return False
        return abs(target - current) <= band * abs(current)

    def _variable_fee_per_contract(self, strangle: Strangle, spot: float, *, buying: bool) -> float:
        costs = self.config.costs
        legs = (strangle.call_quote, strangle.put_quote)
        prices = [q.ask if buying else q.bid for q in legs]
        return sum(min(costs.taker_rate * spot, costs.price_cap * p) for p in prices)

    def _close(self, snap: Snapshot, quotes: Strangle, *, reason: str) -> Fill:
        delta = -self.position
        visible = quotes.buyable_size if delta > 0 else quotes.sellable_size
        if abs(delta) > visible:
            self.stats.forced_beyond_visible += 1
        return self._execute(snap.ts, quotes, delta, snap.spot, reason=reason)

    def _execute(self, ts: float, strangle: Strangle, contracts: float, spot: float, *, reason: str) -> Fill:
        buying = contracts > 0
        slip = self.config.costs.slippage_bps / 1e4
        qty = abs(contracts)
        legs = (strangle.call_quote, strangle.put_quote)
        prices = [(q.ask * (1 + slip)) if buying else (q.bid * (1 - slip)) for q in legs]
        fees = sum(self.config.costs.leg_fee(qty, p, spot) for p in prices)
        price = sum(prices)
        self.cash -= contracts * price + fees
        self.fees_paid += fees
        self.position += contracts
        if abs(self.position) < _TINY:
            self.position, self.held = 0.0, None
        else:
            self.held = strangle
        fill = Fill(ts, strangle.id, contracts, price, fees, reason)
        self.fills.append(fill)
        return fill
