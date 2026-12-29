"""Deribit contract rules for linear USDC options under segregated standard margin (S:SM).

Checked 2026-12-29 against Deribit's public documentation:
  sizes, margin   https://support.deribit.com/hc/en-us/articles/31424932728093-Linear-USDC-Options
  margin balance  https://support.deribit.com/hc/en-us/articles/25944811317149
  liquidation     https://support.deribit.com/hc/en-us/articles/25944769313309-Liquidations
  fees            https://support.deribit.com/hc/en-us/articles/25944746248989-Fees

These are fixed copies of the published values; Deribit can change them.
"""

from __future__ import annotations

from dataclasses import dataclass

from crypto_straddle.core import Option


@dataclass(frozen=True, slots=True)
class OptionSpec:
    min_order: float  # coin units
    initial: float
    initial_floor: float
    maintenance: float


SPECS = {
    "BTC": OptionSpec(min_order=0.01, initial=0.15, initial_floor=0.10, maintenance=0.075),
    "ETH": OptionSpec(min_order=0.1, initial=0.20, initial_floor=0.13, maintenance=0.10),
}


def _spec(underlying: str) -> OptionSpec:
    try:
        return SPECS[underlying]
    except KeyError:
        raise ValueError(f"no Deribit option contract rules for {underlying!r}") from None


@dataclass(frozen=True, slots=True)
class DeribitRules:
    """``spot`` is the index. It also stands in for the underlying mark price."""

    liquidation_rate: float = 0.0019
    liquidation_price_cap: float = 0.25

    def lot(self, underlying: str) -> float:
        return _spec(underlying).min_order

    def initial_margin(self, option: Option, spot: float, mark: float) -> float:
        spec = _spec(option.underlying)
        if option.is_call:
            otm = max(option.strike - spot, 0.0)
            return max(spec.initial - otm / spot, spec.initial_floor) * spot + mark
        otm = max(spot - option.strike, 0.0)
        return max((spec.initial - otm / spot) * spot, spec.initial_floor * option.strike) + mark

    def maintenance_margin(self, option: Option, spot: float, mark: float) -> float:
        base = spot if option.is_call else min(spot, option.strike)
        return _spec(option.underlying).maintenance * base + mark

    def liquidation_fee(self, units: float, price: float, spot: float) -> float:
        return abs(units) * min(
            self.liquidation_rate * spot, self.liquidation_price_cap * abs(price)
        )
