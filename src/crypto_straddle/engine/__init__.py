"""The trading loop, its event log, results, and performance metrics."""

from crypto_straddle.engine.events import EVENTS_FILE, EventLog, EventSink
from crypto_straddle.engine.loop import run
from crypto_straddle.engine.metrics import max_drawdown, sharpe, summarize
from crypto_straddle.engine.results import RunResult

__all__ = [
    "EVENTS_FILE",
    "EventLog",
    "EventSink",
    "RunResult",
    "max_drawdown",
    "run",
    "sharpe",
    "summarize",
]
