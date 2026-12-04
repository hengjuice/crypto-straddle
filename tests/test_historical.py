import json
from decimal import Decimal

import pandas as pd
import pytest

from trading_system.data import coinbase
from trading_system.runners.historical import execution_quotes, run_historical


def candle(timestamp, price=100):
    return [timestamp, price - 10, price + 10, price, price, 1]


def test_normalization_sorts_deduplicates_and_filters_overhang():
    rows = coinbase.normalize([[candle(7200), candle(3600), candle(0)], [candle(3600)]], 0, 7200)
    assert [r["start"] for r in rows] == ["0", "3600"]


def test_normalization_rejects_gaps_conflicts_and_bad_prices():
    with pytest.raises(ValueError, match="Missing"):
        coinbase.normalize([[candle(0)]], 0, 7200)
    with pytest.raises(ValueError, match="Conflicting"):
        coinbase.normalize([[candle(0), candle(0, 101)]], 0, 3600)
    with pytest.raises(ValueError, match="OHLC"):
        coinbase.normalize([[[0, 110, 120, 100, 115, 1]]], 0, 3600)


def dataset(tmp_path, monkeypatch, prices):
    start = coinbase.utc_seconds("2025-01-01")
    rows = [candle(start + i * 3600, price) for i, price in enumerate(prices)]

    def fake_fetch(path, params=None):
        if path == "/products/BTC-USD":
            return json.dumps(
                {"id": "BTC-USD", "base_increment": "0.00000001", "quote_increment": "0.01"}
            ).encode()
        return json.dumps(list(reversed(rows))).encode()

    monkeypatch.setattr(coinbase, "fetch", fake_fetch)
    monkeypatch.setattr(coinbase.time, "sleep", lambda _: None)
    target = tmp_path / "dataset"
    coinbase.download(start, start + len(prices) * 3600, target)
    return target


def test_saved_catalog_next_open_fills_fees_and_reproducibility(tmp_path, monkeypatch):
    target = dataset(
        tmp_path, monkeypatch, [100, 110, 120, 130, 140, 120, 100, 80, 90, 110, 130, 150]
    )
    first, second = tmp_path / "first", tmp_path / "second"
    summary = run_historical(target, first, fast=2, slow=3)
    assert summary == run_historical(target, second, fast=2, slow=3)
    assert summary["fills"] >= 2
    assert summary["fees_usd"] > 0
    assert summary["accounting_reconciled"]
    fills = pd.read_csv(first / "fills.csv")
    signals = pd.read_csv(first / "signals.csv")
    _, rows, _ = coinbase.load_dataset(target)
    quotes = {q.ts_init: q for q in execution_quotes(rows, Decimal("5"))}
    assert len(signals) == len(rows) - 3 + 1
    for fill in fills.to_dict("records"):
        ts = pd.Timestamp(fill["ts_last"]).value
        # Every execution uses the opening quote strictly after a completed candle.
        previous_signal = signals.loc[signals["ts_signal"] < ts].iloc[-1]
        assert ts - int(previous_signal["ts_signal"]) == 1
        assert bool(previous_signal["target_long"]) == (fill["side"] == "BUY")
        quote = quotes[ts]
        expected = quote.ask_price if fill["side"] == "BUY" else quote.bid_price
        assert Decimal(str(fill["avg_px"])) == Decimal(str(expected))
    pd.testing.assert_frame_equal(
        pd.read_csv(first / "equity.csv"), pd.read_csv(second / "equity.csv")
    )


def test_no_trade_run_and_dataset_checksum(tmp_path, monkeypatch):
    target = dataset(tmp_path, monkeypatch, [120, 115, 110, 105, 100, 95, 90, 85])
    summary = run_historical(target, tmp_path / "report", fast=2, slow=3)
    assert summary["fills"] == 0
    assert summary["ending_equity_usd"] == 10000
    with (target / "candles.csv").open("a") as file:
        file.write("tampered")
    with pytest.raises(ValueError, match="checksum"):
        coinbase.load_dataset(target)
