"""Concrete strategies, one per file. Register each in ``strategies/__init__.py``."""

from crypto_straddle.strategies.library.flat import StayFlat
from crypto_straddle.strategies.library.vol_gap import VolGap

__all__ = ["StayFlat", "VolGap"]
