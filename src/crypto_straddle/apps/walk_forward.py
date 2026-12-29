"""Walk-forward evaluation: choose parameters on one window, test them on the next.

Every test window is later than the window its parameters were chosen on, and the two
results are never mixed: only test-window fills and equity count as out-of-sample.
"""

from __future__ import annotations

import itertools
import json
from bisect import bisect_left
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import pandas as pd

from crypto_straddle.apps.backtest import venue_config
from crypto_straddle.core import Snapshot
from crypto_straddle.engine import RunResult, run, summarize
from crypto_straddle.execution import BrokerConfig, Fill
from crypto_straddle.strategies import Context, SpotHistory, Strategy
from crypto_straddle.venues import accounting_for

Params = dict[str, Any]
OBJECTIVES = ("pnl", "sharpe")
# A recording stopped "after 14 days" ends just short of 14 days, so the last test window
# may miss up to this share of its length and still count as complete.
END_TOLERANCE = 0.01


@dataclass(frozen=True, slots=True)
class Fold:
    """Train on ``[train_start, test_start)``, then test on ``[test_start, test_end)``."""

    index: int
    train_start: float
    test_start: float
    test_end: float


@dataclass
class FoldResult:
    fold: Fold
    params: Params
    train: RunResult  # the chosen parameters on the window they were chosen on
    test: RunResult
    candidates: list[dict[str, Any]]  # training score of every parameter set
    train_max_gap: float
    test_max_gap: float

    def report(self) -> dict[str, Any]:
        def window(start: float, end: float, result: RunResult, gap: float) -> dict[str, Any]:
            return {
                "start": start,
                "end": end,
                "snapshots": len(result.times),
                "max_gap_seconds": gap,
                "trades": len(result.fills),
                "fees_paid": result.fees_paid,
                "metrics": result.metrics,
            }

        f = self.fold
        return {
            "fold": f.index,
            "params": self.params,
            "in_sample": window(f.train_start, f.test_start, self.train, self.train_max_gap),
            "out_of_sample": window(f.test_start, f.test_end, self.test, self.test_max_gap),
        }


@dataclass
class WalkForwardResult:
    strategy: str
    config: BrokerConfig
    train_seconds: float
    test_seconds: float
    objective: str
    candidates: int
    folds: list[FoldResult] = field(default_factory=list)
    skipped: list[dict[str, Any]] = field(default_factory=list)
    unused_seconds: float = 0.0  # end of the recording, too short for another test window
    extra: dict[str, Any] = field(default_factory=dict)

    def out_of_sample_equity(self) -> pd.DataFrame:
        """Test windows joined end to end.

        Each window starts flat with the same capital, so profits add up rather than compound.
        """
        rows: list[tuple[int, float, float, float, str]] = []
        carried = 0.0
        for item in self.folds:
            test = item.test
            rows.extend(
                (item.fold.index, ts, equity + carried, position, package_id)
                for ts, equity, position, package_id in zip(
                    test.times, test.equity, test.positions, test.package_ids
                )
            )
            carried += test.metrics["pnl"]
        return pd.DataFrame(rows, columns=["fold", "ts", "equity", "position", "package_id"])

    def report(self) -> dict[str, Any]:
        config = asdict(self.config)
        config["costs"] = repr(self.config.costs)
        curve = self.out_of_sample_equity()
        return {
            "mode": "walk-forward",
            "strategy": self.strategy,
            "config": config,
            "train_seconds": self.train_seconds,
            "test_seconds": self.test_seconds,
            "objective": self.objective,
            "candidates": self.candidates,
            "out_of_sample": {
                "folds": len(self.folds),
                "profitable_folds": sum(f.test.metrics["pnl"] > 0 for f in self.folds),
                "snapshots": len(curve),
                "trades": sum(len(f.test.fills) for f in self.folds),
                "fees_paid": sum(f.test.fees_paid for f in self.folds),
                "metrics": summarize(
                    curve["ts"].tolist(), curve["equity"].tolist(), self.config.capital
                ),
            },
            "folds_without_training_trades": [
                f.fold.index for f in self.folds if all(c["trades"] == 0 for c in f.candidates)
            ],
            "folds": [f.report() for f in self.folds],
            "skipped_folds": self.skipped,
            "unused_seconds": self.unused_seconds,
            **self.extra,
        }

    def save(self, out_dir: Path) -> None:
        """``report.json``, plus out-of-sample equity and fills, and in-sample candidate scores."""
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "report.json").write_text(json.dumps(self.report(), indent=2, default=str))
        self.out_of_sample_equity().to_parquet(out_dir / "oos_equity.parquet", index=False)
        pd.DataFrame(
            [{"fold": f.fold.index, **asdict(fill)} for f in self.folds for fill in f.test.fills],
            columns=["fold", *Fill.__dataclass_fields__],
        ).to_parquet(out_dir / "oos_fills.parquet", index=False)
        pd.DataFrame(
            [
                {"fold": f.fold.index, **c, "params": json.dumps(c["params"])}
                for f in self.folds
                for c in f.candidates
            ]
        ).to_parquet(out_dir / "in_sample_candidates.parquet", index=False)


def parameter_sets(grid: Mapping[str, Sequence[Any]]) -> list[Params]:
    """Every combination of the grid's values, in the order given."""
    return [dict(zip(grid, values)) for values in itertools.product(*grid.values())]


def plan_folds(
    first_ts: float, last_ts: float, train_seconds: float, test_seconds: float
) -> list[Fold]:
    """Rolling windows that step forward by one test window, so test windows never overlap."""
    if not (train_seconds > 0 and test_seconds > 0):
        raise ValueError("training and test windows must be longer than zero")
    folds: list[Fold] = []
    while True:
        train_start = first_ts + len(folds) * test_seconds
        test_start = train_start + train_seconds
        test_end = test_start + test_seconds
        if test_end > last_ts + END_TOLERANCE * test_seconds:
            return folds
        folds.append(Fold(len(folds) + 1, train_start, test_start, test_end))


def walk_forward(
    source: Iterable[Snapshot],
    make: Callable[[Params], Strategy],
    candidates: Sequence[Params],
    *,
    train_seconds: float,
    test_seconds: float,
    objective: str = "pnl",
    config: BrokerConfig | None = None,
) -> WalkForwardResult:
    """Choose from ``candidates`` on each training window and test the choice on the next one.

    ``make`` builds a fresh strategy from one parameter set. ``source`` is read twice, so it
    must be re-iterable (a list or a ``RecordingSource``, not a generator). Only one fold is
    held in memory at a time. Fees default to the recorded venue's, as in ``backtest``.
    """
    if objective not in OBJECTIVES:
        raise ValueError(f"unknown objective {objective!r}; choose from {OBJECTIVES}")
    if not candidates:
        raise ValueError("walk-forward needs at least one parameter set")
    if iter(source) is source:
        raise ValueError("walk-forward reads its source twice; pass a list or RecordingSource")

    first = last = None
    for snap in source:
        first = first or snap
        last = snap
    if first is None or last is None:
        raise ValueError("historical source produced no snapshots")
    folds = plan_folds(first.ts, last.ts, train_seconds, test_seconds)
    if not folds:
        raise ValueError(
            f"recording spans {(last.ts - first.ts) / 3600:.2f} hours but one training and test "
            f"window needs {(train_seconds + test_seconds) / 3600:.2f}"
        )

    config = config or venue_config(first.venue)
    result = WalkForwardResult(
        strategy=make(dict(candidates[0])).name,
        config=config,
        train_seconds=train_seconds,
        test_seconds=test_seconds,
        objective=objective,
        candidates=len(candidates),
        unused_seconds=max(0.0, last.ts - folds[-1].test_end),
        extra={
            "venue": first.venue,
            "underlying": first.underlying,
            "product": first.package.kind,
            **accounting_for(first.venue),
        },
    )
    for fold, history, train, test in _windows(source, folds):
        if len(train) < 2 or len(test) < 2:
            result.skipped.append(
                {
                    "fold": fold.index,
                    "reason": "too few snapshots",
                    "train_snapshots": len(train),
                    "test_snapshots": len(test),
                }
            )
            continue
        scores: list[dict[str, Any]] = []
        best: tuple[float, Params, RunResult] | None = None
        for params in candidates:
            trained = run(train, make(dict(params)), config, context=_warm(history))
            value = trained.metrics[objective]
            scores.append(
                {
                    "params": dict(params),
                    "pnl": trained.metrics["pnl"],
                    "sharpe": trained.metrics["sharpe"],
                    "trades": len(trained.fills),
                }
            )
            # Sharpe is undefined for a set that never traded; rank it as zero, like its PnL.
            score = 0.0 if value is None else value
            if best is None or score > best[0]:  # ties keep the earlier parameter set
                best = (score, dict(params), trained)
        assert best is not None
        _, chosen, trained = best
        tested = run(test, make(dict(chosen)), config, context=_warm([*history, *train]))
        result.folds.append(
            FoldResult(
                fold,
                chosen,
                trained,
                tested,
                scores,
                _max_gap(train, fold.train_start, fold.test_start),
                _max_gap(test, fold.test_start, fold.test_end),
            )
        )
    if not result.folds:
        raise ValueError("every fold was skipped: the recording has too few snapshots per window")
    return result


def _windows(
    source: Iterable[Snapshot], folds: Sequence[Fold]
) -> Iterator[tuple[Fold, list[Snapshot], list[Snapshot], list[Snapshot]]]:
    """Each fold with its warm-up history, training and test snapshots, in one pass."""
    keep = SpotHistory().keep_seconds
    stream = iter(source)
    held: list[Snapshot] = []
    pending = next(stream, None)
    for fold in folds:
        while pending is not None and pending.ts < fold.test_end:
            held.append(pending)
            pending = next(stream, None)
        held = held[bisect_left(held, fold.train_start - keep, key=_ts) :]
        train_at = bisect_left(held, fold.train_start, key=_ts)
        test_at = bisect_left(held, fold.test_start, key=_ts)
        yield fold, held[:train_at], held[train_at:test_at], held[test_at:]


def _ts(snap: Snapshot) -> float:
    return snap.ts


def _warm(history: Sequence[Snapshot]) -> Context:
    """Spot prices from before the window, so signals are ready at its first snapshot."""
    context = Context()
    for snap in history:
        context.spot_history.add(snap.ts, snap.spot)
    return context


def _max_gap(snapshots: Sequence[Snapshot], start: float, end: float) -> float:
    """Longest stretch of the window without data, including at its edges."""
    times = [start, *(s.ts for s in snapshots), end]
    return max(b - a for a, b in itertools.pairwise(times))
