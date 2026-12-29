"""Exchange adapters. Register new venues in ``VENUES`` and ``COSTS``."""

from __future__ import annotations

from collections.abc import Callable

from crypto_straddle.execution.costs import CostModel, ProportionalCosts
from crypto_straddle.execution.margin import ContractRules
from crypto_straddle.venues.deribit import DeribitFees, DeribitRules, DeribitVenue
from crypto_straddle.venues.derive import DeriveFees, DeriveVenue
from crypto_straddle.venues.interface import Venue

# name -> factory for a live connection
VENUES: dict[str, Callable[[], Venue]] = {
    "derive": DeriveVenue,
    "deribit": DeribitVenue,
}

# name -> fee model, usable offline (backtests don't need a connection)
COSTS: dict[str, Callable[[], CostModel]] = {
    "derive": DeriveFees,
    "deribit": DeribitFees,
}

# name -> lot sizes, margin and liquidation; venues left out use the simple collateral rule
RULES: dict[str, Callable[[], ContractRules]] = {
    "deribit": DeribitRules,
}


def make_venue(name: str) -> Venue:
    try:
        return VENUES[name]()
    except KeyError:
        raise ValueError(f"unknown venue {name!r}; choose from {sorted(VENUES)}") from None


def costs_for(venue: str) -> CostModel:
    """Fee model for a venue; falls back to a 0.1% proportional fee for unknown venues."""
    factory = COSTS.get(venue)
    return factory() if factory else ProportionalCosts()


def rules_for(venue: str) -> ContractRules | None:
    factory = RULES.get(venue)
    return factory() if factory else None


def accounting_for(venue: str) -> dict[str, str]:
    """Label the supported Deribit ledger explicitly; USDC is not converted to USD."""
    if venue == "deribit":
        return {
            "settlement_currency": "USDC",
            "quote_currency": "USDC",
            "position_unit": "underlying coin units per package",
            "market": "linear_options",
        }
    return {}


__all__ = ["COSTS", "RULES", "VENUES", "Venue", "costs_for", "make_venue", "rules_for"]
