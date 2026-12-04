import pandas as pd

from trading_system.doctor import check_installation
from trading_system.runners.backtest import run_backtest


def test_both_venue_adapters_import():
    checks = check_installation()
    assert checks["nautilus_trader"] == "2.0.0rc10"
    assert checks["coinbase"].startswith("OK")
    assert checks["dydx"].startswith("OK")


def test_backtest_is_repeatable_and_finishes_flat(tmp_path):
    first = tmp_path / "first"
    second = tmp_path / "second"
    summary = run_backtest(first)
    assert summary == run_backtest(second)
    assert summary["bars_processed"] == 12
    assert summary["fills"] == 2
    assert summary["flat_at_end"] is True
    # Ignore generated order IDs: compare economic results between both runs.
    left = pd.read_csv(first / "fills.csv")
    right = pd.read_csv(second / "fills.csv")
    columns = ["instrument_id", "side", "quantity", "status", "avg_px", "filled_qty"]
    assert left["side"].tolist() == ["BUY", "SELL"]
    assert left["status"].tolist() == ["FILLED", "FILLED"]
    assert left["avg_px"].tolist() == [90100.0, 90700.0]
    assert left["filled_qty"].tolist() == [0.001, 0.001]
    pd.testing.assert_frame_equal(left[columns], right[columns])
