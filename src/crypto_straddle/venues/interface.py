"""What every venue adapter must provide.

To add a venue: create ``venues/<name>/`` with a class that satisfies :class:`Venue`
and register it in ``venues/__init__.py``. Nothing else in the codebase changes.
"""

from __future__ import annotations

from typing import Protocol

from crypto_straddle.core import Option, Quote
from crypto_straddle.execution.costs import CostModel


class Venue(Protocol):
    name: str

    def spot(self, underlying: str) -> float:
        """Current index/spot price of the underlying."""
        ...

    def options(self, underlying: str) -> list[Option]:
        """All listed, unexpired options on the underlying."""
        ...

    def option_quotes(self, underlying: str, expiry: int) -> dict[str, Quote]:
        """Top-of-book quotes for every option of one expiry, keyed by instrument name."""
        ...

    # Optional, needed only for delta hedging:
    #   perpetual(underlying) -> PerpQuote | None   top of book and hourly funding
    # plus the venue's perpetual fees in PERP_COSTS in ``venues/__init__.py``.

    def costs(self) -> CostModel:
        """Fee model used when simulating fills on this venue."""
        ...
