import json

import pandas as pd
import pytest
from builders import SAMPLE, Clock, FakeVenue, MovingVenue, snapshot, strangle

from crypto_straddle.apps import backtest, paper_trade
from crypto_straddle.cli import main
from crypto_straddle.data import LiveFeed, RecordingSource, RecordingWriter
from crypto_straddle.engine import max_drawdown, run, sharpe
from crypto_straddle.execution import BrokerConfig, NoCosts
from crypto_straddle.products import Straddle, Strangle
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


class LongAndWatch:
    name = "long-and-watch"

    def __init__(self):
        self.seen = []

    def decide(self, snap, context):
        self.seen.append((context.position > 0, snap.package.id))
        return Decision(Side.LONG, 0.2)


@pytest.mark.parametrize(
    "product, first",
    [(Straddle, "straddle:59000-C|59000-P"), (Strangle, "strangle:61000-C|59000-P")],
)
def test_held_position_survives_a_strike_change_in_paper_and_backtest(
    product, first, tmp_path, monkeypatch
):
    import crypto_straddle.data.live as live

    monkeypatch.setattr(live.time, "sleep", lambda s: None)
    ticks = iter(range(10_000))
    monkeypatch.setattr(live.time, "monotonic", lambda: next(ticks) * 0.5)
    clock = Clock()

    def advancing_clock():
        clock.now += 0.5
        return clock.now

    venue = MovingVenue([60_000, 60_000, 60_000, 62_000, 62_000, 62_500])
    feed = LiveFeed(venue, product(), clock=advancing_clock)
    config = BrokerConfig(costs=NoCosts(), rebalance_band=10.0)
    strategy = LongAndWatch()
    paper, _ = paper_trade(feed, strategy, minutes=0.1, out_dir=tmp_path, config=config)
    source = RecordingSource([tmp_path / "snapshots.jsonl"])
    assert len({s.package.id for s in source}) > 1  # the selection did move
    replay = backtest(source, LongAndWatch(), config)

    for result in (paper, replay):
        assert [(f.reason, f.package_id) for f in result.fills] == [
            ("signal", first),
            ("close", first),
        ]
        assert result.stats.rolls == 0
        assert set(result.package_ids) == {first}
        assert result.equity[4] > result.equity[2]  # marked at live prices, not frozen
    assert replay.equity == pytest.approx(paper.equity)
    assert all(package == first for holding, package in strategy.seen if holding)


def test_version_2_recordings_still_close_when_the_selected_strike_changes(tmp_path):
    path = tmp_path / "v2.jsonl"
    with RecordingWriter(path) as rec:
        for ts, package in ((1.0, strangle()), (2.0, strangle()), (3.0, strangle(62_000, 58_000))):
            rec.write(snapshot(ts, package=package))
    result = backtest(RecordingSource([path]), Scripted([Side.LONG] * 3))
    assert [f.reason for f in result.fills] == ["signal", "roll", "signal", "close"]
