"""Simulated delta hedge with a linear perpetual future. Paper only: nothing is ever sent.

The hedge keeps its own ledger. It reads the option position but never changes it, so a run
makes the same option trades with and without the hedge and the two profits add up.

Rule: after each snapshot, compare the net delta (options + perpetual, in coins) with
``band * |option contracts|``. Outside the band, trade back to zero net delta. When the
option position is closed, the hedge is closed whatever its size.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from crypto_straddle.core import PerpQuote, Quote, Snapshot
from crypto_straddle.execution.broker import PaperBroker
from crypto_straddle.execution.costs import CostModel, NoCosts

_TINY = 1e-9


@dataclass(frozen=True)
class HedgeConfig:
    band: float = 0.10  # net delta tolerated per option package contract, in coins
    costs: CostModel | None = None  # None: the app fills in the venue's perpetual fees
    slippage_bps: float = 0.0
    cap_to_visible_size: bool = True
    # For recordings without perpetual quotes: trade at spot +/- an assumed half spread.
    use_spot_proxy: bool = False
    proxy_half_spread_bps: float = 2.0

    def __post_init__(self) -> None:
        if not (math.isfinite(self.band) and self.band >= 0):
            raise ValueError("hedge band must be zero or positive")


@dataclass(frozen=True, slots=True)
class HedgeFill:
    ts: float
    instrument: str
    units: float  # coins, + bought, - sold
    price: float  # after slippage
    fees: float
    reason: str  # "rebalance" | "close"


class DeltaHedger:
    def __init__(self, config: HedgeConfig = HedgeConfig()) -> None:
        self.config = config
        self.costs = config.costs or NoCosts()
        self.position = 0.0  # coins, negative when short
        self.fills: list[HedgeFill] = []
        self.fees_paid = 0.0
        self.funding = 0.0  # received (+) or paid (-)
        self.spread_cost = 0.0  # cost of trading away from mid, already inside price PnL
        self.missing_quotes = 0  # snapshots without a usable perpetual quote
        self.missing_delta = 0  # snapshots where the held package had no delta
        self.capped_by_size = 0
        self.unpriced_funding_seconds = 0.0  # time hedged while no funding rate was known
        self._trade_cash = 0.0
        self._target: float | None = None  # decided on one snapshot, filled on the next
        self._last: PerpQuote | None = None
        self._last_ts: float | None = None

    # --- valuation -----------------------------------------------------------

    @property
    def price_pnl(self) -> float:
        """Trading profit at the exit price: a long hedge at the bid, a short one at the ask."""
        if self._last is None or abs(self.position) < _TINY:
            return self._trade_cash
        quote = self._last.quote
        return self._trade_cash + self.position * (quote.bid if self.position > 0 else quote.ask)

    @property
    def pnl(self) -> float:
        return self.price_pnl + self.funding - self.fees_paid

    # --- order flow ----------------------------------------------------------

    def on_snapshot(self, snap: Snapshot) -> None:
        """Charge funding since the last snapshot, then fill the hedge decided there."""
        self._accrue_funding(snap.ts)
        perp = self._market(snap)
        if perp is None:
            self.missing_quotes += 1
            return
        self._last = perp
        if self._target is None:
            return
        units = self._target - self.position
        self._target = None
        if self.config.cap_to_visible_size:
            visible = perp.quote.ask_size if units > 0 else perp.quote.bid_size
            if abs(units) > visible:
                self.capped_by_size += 1
                units = math.copysign(visible, units)
        if abs(units) >= _TINY:
            self._execute(snap.ts, perp.quote, units, "rebalance")

    def decide(self, broker: PaperBroker) -> None:
        """Choose the hedge to fill on the next snapshot from the options held now."""
        self._target = None
        contracts = broker.position
        if abs(contracts) < _TINY or broker.held is None:
            if abs(self.position) >= _TINY:
                self._target = 0.0
            return
        net = self.net_delta(broker)
        if net is None:  # keep the current hedge rather than guess
            self.missing_delta += 1
        elif abs(net) > self.config.band * abs(contracts):
            self._target = self.position - net

    def net_delta(self, broker: PaperBroker) -> float | None:
        """Options plus hedge, in coins; None if the held package has no delta."""
        if abs(broker.position) < _TINY or broker.held is None:
            return self.position
        delta = broker.held.delta
        return None if delta is None else broker.position * delta + self.position

    def close_all(self, ts: float) -> None:
        """End-of-run exit at the last known quote. Never capped: a run must finish flat."""
        self._target = None
        if abs(self.position) >= _TINY:
            assert self._last is not None
            self._execute(ts, self._last.quote, -self.position, "close")

    def report(self) -> dict[str, Any]:
        return {
            "pnl": self.pnl,
            "price_pnl": self.price_pnl,
            "funding": self.funding,
            "fees_paid": self.fees_paid,
            "spread_cost_in_price_pnl": self.spread_cost,
            "trades": len(self.fills),
            "price_source": "spot_proxy" if self.config.use_spot_proxy else "perpetual",
            "band": self.config.band,
            "costs": repr(self.costs),
            "slippage_bps": self.config.slippage_bps,
            "proxy_half_spread_bps": (
                self.config.proxy_half_spread_bps if self.config.use_spot_proxy else None
            ),
            "missing_quotes": self.missing_quotes,
            "missing_delta": self.missing_delta,
            "capped_by_size": self.capped_by_size,
            "hours_without_funding_rate": self.unpriced_funding_seconds / 3600,
        }

    # --- internals -----------------------------------------------------------

    def _market(self, snap: Snapshot) -> PerpQuote | None:
        if self.config.use_spot_proxy:
            half = snap.spot * self.config.proxy_half_spread_bps / 1e4
            bid, ask = snap.spot - half, snap.spot + half
            name = f"{snap.underlying}-SPOT-PROXY"
            return PerpQuote(Quote(name, bid, ask, math.inf, math.inf, snap.spot, snap.ts))
        perp = snap.perp
        return perp if perp is not None and perp.quote.two_sided else None

    def _accrue_funding(self, ts: float) -> None:
        elapsed = 0.0 if self._last_ts is None else max(0.0, ts - self._last_ts)
        self._last_ts = ts
        if self._last is None or abs(self.position) < _TINY:
            return
        rate = self._last.funding_rate
        if rate is None:
            self.unpriced_funding_seconds += elapsed
            return
        price = self._last.quote.mark if self._last.quote.mark > 0 else self._last.quote.mid
        self.funding -= self.position * price * rate * elapsed / 3600

    def _execute(self, ts: float, quote: Quote, units: float, reason: str) -> None:
        slip = self.config.slippage_bps / 1e4
        price = quote.ask * (1 + slip) if units > 0 else quote.bid * (1 - slip)
        fees = self.costs.leg_fee(abs(units), price, price)
        self._trade_cash -= units * price
        self.spread_cost += units * (price - quote.mid)
        self.fees_paid += fees
        self.position += units
        if abs(self.position) < _TINY:
            self.position = 0.0
        self.fills.append(HedgeFill(ts, quote.name, units, price, fees, reason))
