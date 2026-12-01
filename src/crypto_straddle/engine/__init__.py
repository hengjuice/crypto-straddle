"""The trading loop, its results, and performance metrics."""

from crypto_straddle.engine.loop import run
from crypto_straddle.engine.metrics import max_drawdown, sharpe, summarize
from crypto_straddle.engine.results import RunResult

__all__ = ["RunResult", "max_drawdown", "run", "sharpe", "summarize"]
