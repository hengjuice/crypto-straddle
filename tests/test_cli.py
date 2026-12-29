import json
from pathlib import Path

import pytest

from trading_system.catalog import strategy_catalog
from trading_system.cli import main

SAMPLE = Path(__file__).parent / "options/fixtures/derive_btc_strangle_sample.jsonl"


def test_catalog_lists_runnable_combinations(capsys):
    assert main(["list"]) == 0
    output = capsys.readouterr().out
    assert "ema" in output and "coinbase" in output
    assert "vol-gap" in output and "derive" in output
    assert strategy_catalog()["ema"].modes == ("backtest",)


@pytest.mark.parametrize(
    "argv, message",
    [
        (["paper", "--strategy", "ema", "--venue", "coinbase"], "supports modes"),
        (["backtest", "--strategy", "ema", "--venue", "derive"], "supports exchanges"),
        (["backtest", "--strategy", "missing", "--venue", "derive"], "unknown strategy"),
        (["record", "--venue", "coinbase"], "record supports options"),
        (["download", "--venue", "derive"], "supports only coinbase"),
        (["list", "--typo"], "unrecognized arguments"),
    ],
)
def test_unsupported_requests_fail_before_running(argv, message, capsys):
    with pytest.raises(SystemExit) as exc:
        main(argv)
    assert exc.value.code == 2
    assert message in capsys.readouterr().err


def test_unified_options_backtest_writes_real_results(tmp_path):
    output = tmp_path / "flat"
    assert (
        main(
            [
                "backtest",
                "--strategy",
                "flat",
                "--venue",
                "derive",
                "--data",
                str(SAMPLE),
                "--out",
                str(output),
            ]
        )
        == 0
    )
    report = json.loads((output / "report.json").read_text())
    assert report["strategy"] == "flat"
    assert report["venue"] == "derive"
    assert report["snapshots"] > 0
    assert report["metrics"]["pnl"] == 0
    assert (output / "equity.parquet").is_file()


def test_wrong_recording_venue_rejected_before_results(tmp_path):
    records = [json.loads(line) for line in SAMPLE.read_text().splitlines() if line.strip()]
    records[-1]["venue"] = "other"
    source = tmp_path / "mixed.jsonl"
    source.write_text("\n".join(json.dumps(record) for record in records))
    output = tmp_path / "results"
    with pytest.raises(ValueError, match="one backtest must use one venue"):
        main(
            [
                "backtest",
                "--strategy",
                "flat",
                "--venue",
                "derive",
                "--data",
                str(source),
                "--out",
                str(output),
            ]
        )
    assert not output.exists()


def test_recording_from_other_venue_is_rejected(tmp_path):
    records = [json.loads(line) for line in SAMPLE.read_text().splitlines() if line.strip()]
    for record in records:
        record["venue"] = "other"
    source = tmp_path / "other.jsonl"
    source.write_text("\n".join(json.dumps(record) for record in records))
    with pytest.raises(ValueError, match="does not match"):
        main(
            [
                "backtest",
                "--strategy",
                "flat",
                "--venue",
                "derive",
                "--data",
                str(source),
                "--output",
                str(tmp_path / "results"),
            ]
        )


def test_other_venue_at_same_timestamp_is_not_silently_dropped(tmp_path):
    from crypto_straddle.data import RecordingSource

    record = json.loads(SAMPLE.read_text().splitlines()[0])
    other = {**record, "venue": "other"}
    source = tmp_path / "mixed.jsonl"
    source.write_text(json.dumps(record) + "\n" + json.dumps(other))
    with pytest.raises(ValueError, match="one backtest must use one venue"):
        list(RecordingSource([source]))


def test_unified_ema_backtest_runs_saved_dataset(tmp_path, monkeypatch):
    from test_historical import dataset

    target = dataset(
        tmp_path, monkeypatch, [100, 110, 120, 130, 140, 120, 100, 80, 90, 110, 130, 150]
    )
    output = tmp_path / "ema"
    assert (
        main(
            [
                "backtest",
                "--strategy",
                "ema",
                "--venue",
                "coinbase",
                "--dataset",
                str(target),
                "--output",
                str(output),
                "--fast",
                "2",
                "--slow",
                "3",
            ]
        )
        == 0
    )
    report = json.loads((output / "summary.json").read_text())
    assert report["accounting_reconciled"] is True
    assert report["fills"] >= 2


def test_paper_forwards_venue_strategy_and_parameters(monkeypatch):
    import trading_system.cli as cli

    calls = []
    monkeypatch.setattr(cli, "_options", lambda argv: calls.append(argv) or 0)
    assert (
        main(
            [
                "paper",
                "--strategy",
                "vol-gap",
                "--venue",
                "derive",
                "--minutes",
                "5",
            ]
        )
        == 0
    )
    assert calls == [
        [
            "paper",
            "--strategy",
            "vol-gap",
            "--venue",
            "derive",
            "--minutes",
            "5",
        ]
    ]


def test_unified_walk_forward_reports_out_of_sample(tmp_path):
    output = tmp_path / "wf"
    argv = ["walk-forward", "--strategy", "vol-gap", "--venue", "derive", "--data", str(SAMPLE)]
    argv += ["--train-hours", "0.02", "--test-hours", "0.01", "--output", str(output)]
    assert main(argv) == 0
    report = json.loads((output / "report.json").read_text())
    assert report["mode"] == "walk-forward"
    assert report["out_of_sample"]["folds"] == len(report["folds"]) > 0
