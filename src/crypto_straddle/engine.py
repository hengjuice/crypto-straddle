"""Run a strategy over snapshots, from a recording or a live stream."""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import pandas as pd

from crypto_straddle.broker import BrokerConfig, BrokerStats, Fill, PaperBroker
from crypto_straddle.market import Snapshot
from crypto_straddle.metrics import summarize
from crypto_straddle.strategy import SpotHistory, Strategy


@dataclass
class RunResult:
    strategy: str
    config: BrokerConfig
    times: list[float] = field(default_factory=list)
    equity: list[float] = field(default_factory=list)
    positions: list[float] = field(default_factory=list)
    strangle_ids: list[str] = field(default_factory=list)
    fills: list[Fill] = field(default_factory=list)
    stats: BrokerStats = field(default_factory=BrokerStats)
    fees_paid: float = 0.0
    metrics: dict[str, Any] = field(default_factory=dict)
    extra: dict[str, Any] = field(default_factory=dict)

    def report(self) -> dict[str, Any]:
        return {
            "strategy": self.strategy,
            "config": asdict(self.config),
            "snapshots": len(self.times),
            "strangles_seen": len(set(self.strangle_ids)),
            "metrics": self.metrics,
            "trades": len(self.fills),
            "fees_paid": self.fees_paid,
            "broker": asdict(self.stats),
            **self.extra,
        }

    def save(self, out_dir: Path) -> None:
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "report.json").write_text(json.dumps(self.report(), indent=2, default=str))
        pd.DataFrame(
            {"ts": self.times, "equity": self.equity, "position": self.positions, "strangle_id": self.strangle_ids}
        ).to_parquet(out_dir / "equity.parquet", index=False)
        pd.DataFrame([asdict(f) for f in self.fills], columns=list(Fill.__dataclass_fields__)).to_parquet(
            out_dir / "fills.parquet", index=False
        )


def run(snapshots: Iterable[Snapshot], strategy: Strategy, config: BrokerConfig = BrokerConfig()) -> RunResult:
    """Each decision is filled on the *next* snapshot, so a strategy never trades on prices
    it has not yet had time to react to. Works the same on a list or a live generator."""
    broker = PaperBroker(config)
    history = SpotHistory()
    result = RunResult(strategy=strategy.name, config=config)
    pending = None
    last: Snapshot | None = None
    for snap in snapshots:
        broker.sync(snap)
        if pending is not None:
            broker.rebalance(snap, pending)
        history.add(snap.ts, snap.spot)
        result.times.append(snap.ts)
        result.equity.append(broker.equity(snap))
        result.positions.append(broker.position)
        result.strangle_ids.append(snap.strangle.id)
        pending = strategy.decide(snap, history)
        last = snap
    if last is None:
        raise ValueError("no snapshots to run on")
    broker.close_all(last)
    result.equity[-1] = broker.cash
    result.positions[-1] = broker.position
    result.fills = broker.fills
    result.stats = broker.stats
    result.fees_paid = broker.fees_paid
    result.metrics = summarize(result.times, result.equity, config.capital)
    return result
