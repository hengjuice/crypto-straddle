"""Exchange adapters. Register new venues in ``VENUES`` and ``COSTS``."""

from __future__ import annotations

from collections.abc import Callable

from crypto_straddle.execution.costs import CostModel, PerpFees, ProportionalCosts
from crypto_straddle.venues.deribit import DeribitFees, DeribitVenue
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

# name -> taker fees for the perpetual used by the delta hedge, as returned for
# BTC by each venue's public ``get_instrument`` on 2026-12-29. Derive's help page lists a $0.10
# base fee instead of $0.01. Check the venue's current schedule before trusting results.
PERP_COSTS: dict[str, Callable[[], CostModel]] = {
    "derive": lambda: PerpFees(taker_rate=0.0003, base_fee=0.01),
    "deribit": lambda: PerpFees(taker_rate=0.00035),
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


def perp_costs_for(venue: str) -> CostModel:
    """Perpetual fee model for a venue; falls back to 0.05% of notional for unknown venues."""
    factory = PERP_COSTS.get(venue)
    return factory() if factory else PerpFees()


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


__all__ = [
    "COSTS",
    "PERP_COSTS",
    "VENUES",
    "Venue",
    "accounting_for",
    "costs_for",
    "make_venue",
    "perp_costs_for",
]
