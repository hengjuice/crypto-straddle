"""End-to-end workflows built from the other packages: record, backtest, paper-trade."""

from crypto_straddle.apps.backtest import backtest
from crypto_straddle.apps.paper import paper_trade
from crypto_straddle.apps.record import record

__all__ = ["backtest", "paper_trade", "record"]
