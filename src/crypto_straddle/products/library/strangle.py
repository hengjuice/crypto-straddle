"""OTM strangle: nearest tradable call above spot + nearest tradable put below spot."""

from __future__ import annotations

from dataclasses import dataclass, field

from crypto_straddle.core import Leg, Package
from crypto_straddle.products.interface import LiquidityRules, MarketView


@dataclass
class Strangle:
    rules: LiquidityRules = field(default_factory=LiquidityRules)
    name: str = "strangle"

    def select(self, market: MarketView) -> Package | None:
        """Walk outward past thin strikes; if an expiry has no tradable pair, try the next."""
        for expiry in market.expiries(self.rules.min_hours_to_expiry)[: self.rules.max_expiries]:
            chain = market.chain(expiry)
            quotes = market.quotes(expiry)
            calls = sorted(
                (o for o in chain if o.is_call and o.strike > market.spot), key=lambda o: o.strike
            )
            puts = sorted(
                (o for o in chain if not o.is_call and o.strike < market.spot),
                key=lambda o: -o.strike,
            )
            call = next((o for o in calls if self.rules.tradable(quotes.get(o.name))), None)
            put = next((o for o in puts if self.rules.tradable(quotes.get(o.name))), None)
            if call is not None and put is not None:
                return Package(
                    self.name, (Leg(call, quotes[call.name]), Leg(put, quotes[put.name]))
                )
        return None
