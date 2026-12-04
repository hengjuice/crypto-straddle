import json

import pandas as pd
import pytest
from builders import SAMPLE, Clock, FakeVenue, snapshot, strangle

from crypto_straddle.apps import backtest, paper_trade
from crypto_straddle.cli import main
from crypto_straddle.data import LiveFeed, RecordingSource
from crypto_straddle.engine import max_drawdown, run, sharpe
from crypto_straddle.execution import BrokerConfig, NoCosts
from crypto_straddle.products import Strangle
from crypto_straddle.strategies import Decision, Side, StayFlat


class Scripted:
    name = "scripted"

    def __init__(self, sides):
        self.sides = list(sides)

    def decide(self, snap, context):
        side = self.sides.pop(0)
        return Decision(side, 0.2) if side is not Side.FLAT else Decision.flat()


def test_decisions_fill_on_the_next_snapshot_and_run_ends_flat():
    result = run([snapshot(t) for t in (1.0, 2.0, 3.0)], Scripted([Side.LONG] * 3))
    assert result.positions[0] == 0.0
    assert result.positions[1] > 0.0
    assert result.positions[-1] == 0.0
    assert [f.reason for f in result.fills] == ["signal", "close"]


def test_final_equity_equals_the_cash_flows_of_every_fill():
    snaps = [
        snapshot(float(t), package=strangle(call_bid=500 + t, call_ask=520 + t)) for t in range(6)
    ]
    sides = [Side.LONG, Side.LONG, Side.SHORT, Side.SHORT, Side.FLAT, Side.FLAT]
    result = run(snaps, Scripted(sides), BrokerConfig(rebalance_band=0.0))
    cash = 10_000 - sum(f.contracts * f.price + f.fees for f in result.fills)
    assert result.equity[-1] == pytest.approx(cash)
    assert result.metrics["pnl"] == pytest.approx(cash - 10_000)


def test_run_rejects_empty_input():
    with pytest.raises(ValueError):
        run([], StayFlat())


def test_metrics():
    assert max_drawdown([100, 120, 90, 130]) == pytest.approx(0.25)
    equity = [100, 101, 100.5, 102, 103]
    assert sharpe([0, 4, 8, 12, 16], equity) == pytest.approx(sharpe([0, 1, 2, 3, 4], equity) / 2)
    assert sharpe([0, 1], [100, 101]) is None


def test_backtest_charges_the_recorded_venues_fees():
    result = backtest(RecordingSource([SAMPLE]), Scripted([Side.LONG] * 200))
    assert result.extra["venue"] == "derive"
    assert result.fees_paid > 0
    assert type(result.config.costs).__name__ == "DeriveFees"


def test_paper_trade_records_what_it_trades_and_replays_identically(tmp_path, monkeypatch):
    import crypto_straddle.data.live as live

    monkeypatch.setattr(live.time, "sleep", lambda s: None)
    ticks = iter(range(10_000))
    monkeypatch.setattr(live.time, "monotonic", lambda: next(ticks) * 0.5)
    clock = Clock()

    def advancing_clock():
        clock.now += 0.5
        return clock.now

    feed = LiveFeed(FakeVenue(), Strangle(), clock=advancing_clock)
    result, stats = paper_trade(
        feed,
        Scripted([Side.LONG] * 100),
        minutes=0.1,
        out_dir=tmp_path,
        config=BrokerConfig(costs=NoCosts()),
    )
    assert result is not None and not stats.stopped_early
    replay = backtest(
        RecordingSource([tmp_path / "snapshots.jsonl"]),
        Scripted([Side.LONG] * 100),
        BrokerConfig(costs=NoCosts()),
    )
    assert replay.equity == pytest.approx(result.equity)
    assert json.loads((tmp_path / "report.json").read_text())["product"] == "strangle"


def test_backtest_cli_on_real_recorded_data(tmp_path, capsys):
    out = tmp_path / "bt"
    assert (
        main(["backtest", "--data", str(SAMPLE), "--strategy", "vol-gap", "--out", str(out)]) == 0
    )
    report = json.loads((out / "report.json").read_text())
    fills = pd.read_parquet(out / "fills.parquet")
    equity = pd.read_parquet(out / "equity.parquet")
    assert report["snapshots"] == len(equity) > 100
    assert equity["position"].iloc[-1] == 0.0
    assert report["metrics"]["final_equity"] == pytest.approx(
        10_000 - (fills["contracts"] * fills["price"] + fills["fees"]).sum()
    )
    assert "vol-gap" in capsys.readouterr().out


def test_cli_list(capsys):
    assert main(["list"]) == 0
    out = capsys.readouterr().out
    assert "derive" in out and "straddle" in out and "vol-gap" in out
