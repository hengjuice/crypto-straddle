"""Concrete products, one per file. Register each in ``products/__init__.py``."""

from crypto_straddle.products.library.straddle import Straddle
from crypto_straddle.products.library.strangle import Strangle

__all__ = ["Straddle", "Strangle"]
