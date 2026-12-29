"""Mechanics only: the prices here are synthetic or a 3-minute sample, not evidence of an edge."""

import json
import math

import pandas as pd
import pytest
from builders import SAMPLE, snapshot, strangle

from crypto_straddle.apps import parameter_sets, walk_forward
from crypto_straddle.apps.walk_forward import plan_folds
from crypto_straddle.cli import main
from crypto_straddle.execution import BrokerConfig, NoCosts
from crypto_straddle.strategies import Decision, Side, VolGap

CONFIG = BrokerConfig(costs=NoCosts(), rebalance_band=0.0)


class Always:
    """Holds one side throughout, so the better parameter in any window is known."""

    name = "always"

    def __init__(self, side):
        self.side = Side(side)

    def decide(self, snap, context):
        return Decision.flat() if self.side is Side.FLAT else Decision(self.side, 0.2)


def make(params):
    return Always(**params)


def priced(values):
    """One snapshot per second whose package price follows ``values``."""
    return [
        snapshot(
            float(t),
            package=strangle(call_bid=v, call_ask=v + 1, put_bid=v, put_ask=v + 1, size=1000),
        )
        for t, v in enumerate(values)
    ]


SIDES = parameter_sets({"side": ["LONG", "SHORT"]})
RISE_THEN_FALL = [500 + 5 * t for t in range(20)] + [600 - 5 * t for t in range(21)]


def test_folds_test_only_on_data_after_their_training_window():
    folds = plan_folds(0.0, 50.0, train_seconds=20, test_seconds=10)
    assert [(f.train_start, f.test_start, f.test_end) for f in folds] == [
        (0, 20, 30),
        (10, 30, 40),
        (20, 40, 50),
    ]
    # test windows cover consecutive, non-overlapping time
    assert all(a.test_end == b.test_start for a, b in zip(folds, folds[1:]))


def test_last_window_may_miss_one_poll_but_not_more():
    assert len(plan_folds(0.0, 29.95, 20, 10)) == 1
    assert len(plan_folds(0.0, 29.0, 20, 10)) == 0


@pytest.mark.parametrize("train, test", [(0, 10), (10, 0), (-1, 10), (math.nan, 10)])
def test_windows_must_have_length(train, test):
    with pytest.raises(ValueError, match="longer than zero"):
        plan_folds(0.0, 100.0, train, test)


def test_choice_uses_training_data_and_losses_show_out_of_sample():
    result = walk_forward(
        priced(RISE_THEN_FALL), make, SIDES, train_seconds=20, test_seconds=20, config=CONFIG
    )
    (fold,) = result.folds
    assert fold.params == {"side": "LONG"}  # best while rising
    assert fold.train.metrics["pnl"] > 0 > fold.test.metrics["pnl"]
    report = result.report()
    assert report["out_of_sample"]["metrics"]["pnl"] == pytest.approx(fold.test.metrics["pnl"])
    assert report["folds"][0]["in_sample"]["metrics"]["pnl"] > 0


def test_changing_test_prices_never_changes_the_choice():
    def chosen(values):
        result = walk_forward(
            priced(values), make, SIDES, train_seconds=20, test_seconds=20, config=CONFIG
        )
        return result.folds[0].params, result.folds[0].candidates

    crash, rally = [100.0] * 21, [2000.0] * 21
    assert chosen(RISE_THEN_FALL[:20] + crash) == chosen(RISE_THEN_FALL[:20] + rally)


def test_each_snapshot_is_tested_once_and_pnl_adds_up():
    values = [500 + 40 * math.sin(t / 7) for t in range(101)]
    result = walk_forward(
        priced(values), make, SIDES, train_seconds=40, test_seconds=20, config=CONFIG
    )
    curve = result.out_of_sample_equity()
    assert curve["ts"].tolist() == [float(t) for t in range(40, 100)]
    assert curve["fold"].unique().tolist() == [1, 2, 3]
    pnl = sum(f.test.metrics["pnl"] for f in result.folds)
    fills = [fill for f in result.folds for fill in f.test.fills]
    assert result.report()["out_of_sample"]["metrics"]["pnl"] == pytest.approx(pnl)
    assert pnl == pytest.approx(-sum(f.contracts * f.price + f.fees for f in fills))
    # every window ends flat, so no position leaks into the next one
    assert all(f.test.positions[0] == f.test.positions[-1] == 0.0 for f in result.folds)


def test_signals_are_warm_at_the_first_test_snapshot():
    seen = []

    class Probe(Always):
        def decide(self, snap, context):
            seen.append((snap.ts, context.spot_history.window(1e9)))
            return super().decide(snap, context)

    walk_forward(
        priced([500.0] * 31),
        lambda p: Probe("FLAT"),
        [{}],
        train_seconds=20,
        test_seconds=10,
        config=CONFIG,
    )
    history = {ts: [p[0] for p in points] for ts, points in seen}
    assert history[20.0] == [float(t) for t in range(21)]
    assert all(points[-1] == ts for ts, points in history.items())  # nothing from the future


def test_ties_keep_the_first_set_and_are_reported_when_nothing_traded():
    result = walk_forward(
        priced([500.0] * 31),
        lambda p: VolGap(**p),
        [{"entry": 5.0}, {"entry": 9.0}],
        train_seconds=20,
        test_seconds=10,
        config=CONFIG,
    )
    assert result.folds[0].params == {"entry": 5.0}
    assert result.report()["folds_without_training_trades"] == [1]


def test_fold_inside_a_recording_gap_is_skipped_and_reported():
    snaps = [s for s in priced([500.0] * 61) if not 20 <= s.ts < 30]
    result = walk_forward(snaps, make, SIDES, train_seconds=20, test_seconds=10, config=CONFIG)
    assert [s["fold"] for s in result.skipped] == [1]
    assert [f.fold.index for f in result.folds] == [2, 3, 4]
    assert result.folds[0].train_max_gap == 11.0  # 19s to the window end at 30s


def test_unusable_input_is_rejected():
    snaps = priced([500.0] * 11)
    windows = {"train_seconds": 5, "test_seconds": 5, "config": CONFIG}
    with pytest.raises(ValueError, match="recording spans"):
        walk_forward(snaps, make, SIDES, train_seconds=50, test_seconds=5, config=CONFIG)
    with pytest.raises(ValueError, match="reads its source twice"):
        walk_forward(iter(snaps), make, SIDES, **windows)
    with pytest.raises(ValueError, match="no snapshots"):
        walk_forward([], make, SIDES, **windows)
    with pytest.raises(ValueError, match="objective"):
        walk_forward(snaps, make, SIDES, objective="luck", **windows)


def sample_args(out, *extra):
    return [
        "walk-forward",
        "--data",
        str(SAMPLE),
        "--train-hours",
        "0.02",
        "--test-hours",
        "0.01",
        "--out",
        str(out),
        *extra,
    ]


def test_cli_on_the_recorded_sample(tmp_path, capsys):
    out = tmp_path / "wf"
    params = ["--param", "entry=0.1,0.2", "--param", "min_points=10,20"]
    assert main(sample_args(out, *params)) == 0
    report = json.loads((out / "report.json").read_text())
    equity = pd.read_parquet(out / "oos_equity.parquet")
    fills = pd.read_parquet(out / "oos_fills.parquet")
    scores = pd.read_parquet(out / "in_sample_candidates.parquet")
    oos = report["out_of_sample"]
    assert report["candidates"] == 4 and len(scores) == 4 * oos["folds"]
    assert oos["snapshots"] == len(equity) and oos["trades"] == len(fills)
    assert oos["metrics"]["pnl"] == pytest.approx(
        -(fills["contracts"] * fills["price"] + fills["fees"]).sum()
    )
    assert "DeriveFees" in report["config"]["costs"]
    assert not (out / "events.jsonl").exists()  # the dashboard lists single runs only
    assert "out-of-sample" in capsys.readouterr().out


@pytest.mark.parametrize(
    "param, message",
    [
        ("entrry=0.1", "no parameter"),
        ("name=a,b", "no parameter"),
        ("entry=low", "expected entry"),
        ("entry", "expected entry"),
        ("min_points=1.5", "int values"),
    ],
)
def test_cli_rejects_bad_parameters_before_writing(tmp_path, param, message):
    out = tmp_path / "wf"
    with pytest.raises(ValueError, match=message):
        main(sample_args(out, "--param", param))
    assert not out.exists()
