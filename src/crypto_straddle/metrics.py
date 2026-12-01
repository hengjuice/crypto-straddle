"""Performance statistics from an equity curve with real timestamps."""

from __future__ import annotations

import math
from collections.abc import Sequence

from crypto_straddle.market import SECONDS_PER_YEAR


def max_drawdown(equity: Sequence[float]) -> float:
    peak, worst = -math.inf, 0.0
    for value in equity:
        peak = max(peak, value)
        if peak > 0:
            worst = max(worst, (peak - value) / peak)
    return worst


def sharpe(times: Sequence[float], equity: Sequence[float]) -> float | None:
    """Annualized Sharpe of per-step returns, scaled by the real average step length.

    Returns None when there is too little data to say anything.
    """
    if len(equity) < 3 or len(times) != len(equity):
        return None
    returns = [(b - a) / a for a, b in zip(equity, equity[1:]) if a > 0]
    elapsed = times[-1] - times[0]
    if len(returns) < 2 or elapsed <= 0:
        return None
    mean = sum(returns) / len(returns)
    var = sum((r - mean) ** 2 for r in returns) / (len(returns) - 1)
    if var <= 0:
        return None
    steps_per_year = len(returns) * SECONDS_PER_YEAR / elapsed
    return mean / math.sqrt(var) * math.sqrt(steps_per_year)


def summarize(times: Sequence[float], equity: Sequence[float], capital: float) -> dict[str, float | None]:
    final = equity[-1] if equity else capital
    return {
        "start_equity": capital,
        "final_equity": final,
        "pnl": final - capital,
        "return_pct": (final - capital) / capital * 100 if capital else 0.0,
        "max_drawdown_pct": max_drawdown(equity) * 100,
        "sharpe": sharpe(times, equity),
        "seconds": (times[-1] - times[0]) if len(times) > 1 else 0.0,
    }
