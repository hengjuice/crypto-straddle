"""What to trade.

- ``interface.py``  what every product must implement, plus MarketView and LiquidityRules
- ``library/``      the products themselves, one per file

Register new products in ``PRODUCTS`` below.
"""

from __future__ import annotations

from collections.abc import Callable

from crypto_straddle.products.interface import LiquidityRules, MarketView, Product
from crypto_straddle.products.library import Straddle, Strangle

PRODUCTS: dict[str, Callable[[], Product]] = {
    "strangle": Strangle,
    "straddle": Straddle,
}


def make_product(name: str) -> Product:
    try:
        return PRODUCTS[name]()
    except KeyError:
        raise ValueError(f"unknown product {name!r}; choose from {sorted(PRODUCTS)}") from None


__all__ = [
    "PRODUCTS",
    "LiquidityRules",
    "MarketView",
    "Product",
    "Straddle",
    "Strangle",
    "make_product",
]
