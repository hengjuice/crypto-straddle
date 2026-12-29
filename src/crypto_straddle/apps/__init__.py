"""End-to-end workflows built from the other packages: record, backtest, walk-forward, paper."""

from crypto_straddle.apps.backtest import backtest, venue_config
from crypto_straddle.apps.paper import paper_trade
from crypto_straddle.apps.record import record
from crypto_straddle.apps.walk_forward import parameter_sets, walk_forward

__all__ = ["backtest", "paper_trade", "parameter_sets", "record", "venue_config", "walk_forward"]
