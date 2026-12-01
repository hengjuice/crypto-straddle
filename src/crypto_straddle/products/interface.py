"""Products decide *which* package to trade right now (e.g. which strikes and expiry).

To add a product: create ``library/<name>.py`` with a class that has a
``select(market) -> Package | None`` method, then register it in ``products/__init__.py``.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Protocol

from crypto_straddle.core import Option, Package, Quote


@dataclass
class MarketView:
    """One moment of a venue's option market. Quotes are fetched lazily per expiry and cached."""

    underlying: str
    spot: float
    now: float
    options: list[Option]
    fetch_quotes: Callable[[int], Mapping[str, Quote]]
    _quotes: dict[int, Mapping[str, Quote]] = field(default_factory=dict, repr=False)

    def quotes(self, expiry: int) -> Mapping[str, Quote]:
        if expiry not in self._quotes:
            self._quotes[expiry] = self.fetch_quotes(expiry)
        return self._quotes[expiry]

    def expiries(self, min_hours_ahead: float = 0.0) -> list[int]:
        cutoff = self.now + min_hours_ahead * 3600
        return sorted({o.expiry for o in self.options if o.active and o.expiry >= cutoff})

    def chain(self, expiry: int) -> list[Option]:
        return [o for o in self.options if o.active and o.expiry == expiry]


@dataclass(frozen=True, slots=True)
class LiquidityRules:
    min_size: float = 0.01  # contracts visible on both sides of each leg
    max_leg_spread_pct: float = 0.25
    min_hours_to_expiry: float = 6.0  # skip expiries about to settle
    max_expiries: int = 4  # how many expiries to try before giving up

    def tradable(self, quote: Quote | None) -> bool:
        return (
            quote is not None
            and quote.two_sided
            and quote.bid_size >= self.min_size
            and quote.ask_size >= self.min_size
            and quote.spread_pct <= self.max_leg_spread_pct
        )


class Product(Protocol):
    name: str

    def select(self, market: MarketView) -> Package | None:
        """The package to trade now, or None if nothing passes the liquidity rules."""
        ...
