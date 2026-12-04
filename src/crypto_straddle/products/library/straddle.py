"""ATM straddle: call and put at the same strike, the tradable strike closest to spot."""

from __future__ import annotations

from dataclasses import dataclass, field

from crypto_straddle.core import Leg, Package
from crypto_straddle.products.interface import LiquidityRules, MarketView


@dataclass
class Straddle:
    rules: LiquidityRules = field(default_factory=LiquidityRules)
    name: str = "straddle"

    def select(self, market: MarketView) -> Package | None:
        for expiry in market.expiries(self.rules.min_hours_to_expiry)[: self.rules.max_expiries]:
            chain = market.chain(expiry)
            quotes = market.quotes(expiry)
            calls = {o.strike: o for o in chain if o.is_call}
            puts = {o.strike: o for o in chain if not o.is_call}
            for strike in sorted(calls.keys() & puts.keys(), key=lambda k: abs(k - market.spot)):
                call, put = calls[strike], puts[strike]
                if self.rules.tradable(quotes.get(call.name)) and self.rules.tradable(
                    quotes.get(put.name)
                ):
                    return Package(
                        self.name, (Leg(call, quotes[call.name]), Leg(put, quotes[put.name]))
                    )
        return None
