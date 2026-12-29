"""Run results and how they are saved."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import pandas as pd

from crypto_straddle.execution import BrokerConfig, BrokerStats, Fill, HedgeFill


@dataclass
class RunResult:
    strategy: str
    config: BrokerConfig
    times: list[float] = field(default_factory=list)
    equity: list[float] = field(default_factory=list)
    positions: list[float] = field(default_factory=list)
    package_ids: list[str] = field(default_factory=list)
    fills: list[Fill] = field(default_factory=list)
    stats: BrokerStats = field(default_factory=BrokerStats)
    fees_paid: float = 0.0
    metrics: dict[str, Any] = field(default_factory=dict)
    extra: dict[str, Any] = field(default_factory=dict)
    # Delta-hedged runs only. ``equity`` and ``metrics`` then include the hedge, while
    # ``fills``, ``fees_paid`` and ``stats`` always describe the options alone.
    hedge: dict[str, Any] | None = None
    hedge_pnl: list[float] = field(default_factory=list)
    hedge_positions: list[float] = field(default_factory=list)
    hedge_fills: list[HedgeFill] = field(default_factory=list)

    def report(self) -> dict[str, Any]:
        config = asdict(self.config)
        config["costs"] = repr(self.config.costs)
        return {
            "strategy": self.strategy,
            "config": config,
            "snapshots": len(self.times),
            "packages_seen": len(set(self.package_ids)),
            "metrics": self.metrics,
            "trades": len(self.fills),
            "fees_paid": self.fees_paid,
            "broker": asdict(self.stats),
            **({"hedge": self.hedge} if self.hedge is not None else {}),
            **self.extra,
        }

    def save(self, out_dir: Path) -> None:
        """``report.json`` (summary), ``equity.parquet`` (per snapshot), ``fills.parquet`` (per trade).

        Hedged runs add hedge columns to ``equity.parquet`` and write ``hedge_fills.parquet``.
        """
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "report.json").write_text(json.dumps(self.report(), indent=2, default=str))
        columns: dict[str, list[Any]] = {
            "ts": self.times,
            "equity": self.equity,
            "position": self.positions,
            "package_id": self.package_ids,
        }
        if self.hedge is not None:
            columns["hedge_pnl"] = self.hedge_pnl
            columns["hedge_position"] = self.hedge_positions
            pd.DataFrame(
                [asdict(f) for f in self.hedge_fills],
                columns=list(HedgeFill.__dataclass_fields__),
            ).to_parquet(out_dir / "hedge_fills.parquet", index=False)
        pd.DataFrame(columns).to_parquet(out_dir / "equity.parquet", index=False)
        pd.DataFrame(
            [asdict(f) for f in self.fills], columns=list(Fill.__dataclass_fields__)
        ).to_parquet(out_dir / "fills.parquet", index=False)
