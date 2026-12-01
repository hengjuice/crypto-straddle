import json

import pandas as pd
import pytest
from builders import EXPIRY, FIXTURES, quote, snapshot, strangle

from crypto_straddle.broker import BrokerConfig
from crypto_straddle.cli import main
from crypto_straddle.engine import run
from crypto_straddle.feed import LiveFeed, StreamStats, load_snapshots, stream
from crypto_straddle.market import OptionInstrument, Snapshot
from crypto_straddle.strategy import Decision, Side, StayFlat


class Scripted:
    """Returns a fixed list of decisions, one per snapshot."""

    name = "scripted"

    def __init__(self, sides):
        self.sides = list(sides)

    def decide(self, snap, history):
        side = self.sides.pop(0)
        return Decision(side, 0.2) if side is not Side.FLAT else Decision.flat()


def test_decisions_fill_on_the_next_snapshot_and_run_ends_flat():
    snaps = [snapshot(t) for t in (1.0, 2.0, 3.0)]
    result = run(snaps, Scripted([Side.LONG, Side.LONG, Side.LONG]))
    assert result.positions[0] == 0.0
    assert result.positions[1] > 0.0
    assert result.positions[-1] == 0.0
    assert [f.reason for f in result.fills] == ["signal", "close"]


def test_final_equity_matches_cash_flows_of_every_fill():
    snaps = [snapshot(float(t), s=strangle(call_bid=500 + t, call_ask=520 + t)) for t in range(6)]
    result = run(snaps, Scripted([Side.LONG, Side.LONG, Side.SHORT, Side.SHORT, Side.FLAT, Side.FLAT]), BrokerConfig(rebalance_band=0.0))
    cash = 10_000 - sum(f.contracts * f.price + f.fees for f in result.fills)
    assert result.equity[-1] == pytest.approx(cash)
    assert result.metrics["pnl"] == pytest.approx(cash - 10_000)


def test_run_rejects_empty_input():
    with pytest.raises(ValueError):
        run([], StayFlat())


def test_snapshot_round_trips_through_a_record():
    snap = snapshot(5.0)
    assert Snapshot.from_record(json.loads(json.dumps(snap.to_record()))) == snap


class FakeClient:
    def __init__(self):
        self.instrument_loads = 0
        self.spots = [60_000.0]
        self.fail = False

    def option_instruments(self, currency):
        self.instrument_loads += 1
        return [OptionInstrument(f"{k}-{t}", EXPIRY, k, t) for k in (59_000, 61_000, 63_000) for t in ("C", "P")]

    def spot(self, currency):
        if self.fail:
            raise RuntimeError("down")
        return self.spots.pop(0) if len(self.spots) > 1 else self.spots[0]

    def option_quotes(self, expiry, currency):
        return {f"{k}-{t}": quote(f"{k}-{t}", 100, 105) for k in (59_000, 61_000, 63_000) for t in ("C", "P")}


class Clock:
    def __init__(self, now=1_000_000.0):
        self.now = now

    def __call__(self):
        return self.now


def test_feed_reloads_instruments_on_a_timer():
    client, clock = FakeClient(), Clock()
    feed = LiveFeed(client, instrument_refresh_seconds=300, clock=clock)
    feed.poll()
    clock.now += 200
    feed.poll()
    assert client.instrument_loads == 1
    clock.now += 200
    assert feed.poll().strangle.id == "61000-C|59000-P"
    assert client.instrument_loads == 2


def test_stream_saves_each_snapshot_and_stops_cleanly_after_repeated_errors(tmp_path):
    client = FakeClient()
    feed = LiveFeed(client, clock=Clock())
    ticks = iter(range(1000))
    stats = StreamStats()
    out = tmp_path / "rec.jsonl"
    got = []
    for snap in stream(feed, seconds=100, interval=1, save_to=out, stats=stats, max_consecutive_errors=3, sleep=lambda s: None, clock=lambda: next(ticks)):
        got.append(snap)
        if len(got) == 2:
            client.fail = True
    assert len(got) == 2
    assert stats.stopped_early and stats.errors == 3
    assert len(load_snapshots(out)) == 2


def test_backtest_cli_on_real_recorded_data(tmp_path, capsys):
    data = FIXTURES / "btc_sample.jsonl"
    snaps = load_snapshots(data)
    assert len(snaps) > 50
    assert all(s.strangle.call.strike > s.spot > s.strangle.put.strike for s in snaps)
    out = tmp_path / "bt"
    assert main(["backtest", "--data", str(data), "--strategy", "vol-gap", "--out", str(out)]) == 0
    report = json.loads((out / "report.json").read_text())
    assert report["snapshots"] == len(snaps)
    equity = pd.read_parquet(out / "equity.parquet")
    fills = pd.read_parquet(out / "fills.parquet")
    assert equity["position"].iloc[-1] == 0.0
    assert report["metrics"]["final_equity"] == pytest.approx(10_000 - (fills["contracts"] * fills["price"] + fills["fees"]).sum())
    assert "vol-gap" in capsys.readouterr().out
