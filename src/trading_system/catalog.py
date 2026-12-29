"""Supported strategy/venue combinations; importing a binding does not enable trading."""

from dataclasses import dataclass


@dataclass(frozen=True)
class StrategySpec:
    name: str
    engine: str
    venues: tuple[str, ...]
    modes: tuple[str, ...]
    description: str


def strategy_catalog() -> dict[str, StrategySpec]:
    """Include all registered options strategies without a second registration step."""
    from crypto_straddle.strategies import STRATEGIES
    from crypto_straddle.venues import VENUES

    specs = {
        "ema": StrategySpec(
            "ema", "nautilus", ("coinbase",), ("backtest",), "Long-only BTC-USD EMA trend"
        ),
    }
    for name in STRATEGIES:
        if name in specs:
            raise ValueError(f"Strategy name collision: {name}")
        specs[name] = StrategySpec(
            name,
            "options",
            tuple(sorted(VENUES)),
            ("backtest", "walk-forward", "paper"),
            "Option-package strategy",
        )
    return specs
