"""Exchange adapters. Register new venues in ``VENUES`` and ``COSTS``."""

from __future__ import annotations

from collections.abc import Callable

from crypto_straddle.execution.costs import CostModel, ProportionalCosts
from crypto_straddle.venues.interface import Venue
from crypto_straddle.venues.derive import DeriveFees, DeriveVenue

# name -> factory for a live connection
VENUES: dict[str, Callable[[], Venue]] = {
    "derive": DeriveVenue,
}

# name -> fee model, usable offline (backtests don't need a connection)
COSTS: dict[str, Callable[[], CostModel]] = {
    "derive": DeriveFees,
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


__all__ = ["COSTS", "VENUES", "Venue", "costs_for", "make_venue"]
