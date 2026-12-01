"""Record, backtest and paper-trade BTC option strangles on Derive."""

from crypto_straddle.market import OptionInstrument, OptionQuote, Snapshot, Strangle
from crypto_straddle.strategy import Decision, Side, Strategy

__all__ = [
    "Decision",
    "OptionInstrument",
    "OptionQuote",
    "Side",
    "Snapshot",
    "Strangle",
    "Strategy",
]

__version__ = "0.1.0"
