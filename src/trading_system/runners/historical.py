"""Backtest EMA trend on saved Coinbase candles with next-open execution."""

import argparse
import ast
import json
from decimal import ROUND_HALF_UP, Decimal
from importlib.metadata import version
from pathlib import Path

import pandas as pd
from nautilus_trader.backtest import BacktestEngine
from nautilus_trader.common import LogLevel
from nautilus_trader.config import BacktestEngineConfig, LoggerConfig
from nautilus_trader.execution import MakerTakerFeeModel
from nautilus_trader.model import (
    AccountType,
    Currency,
    Money,
    OmsType,
    Price,
    Quantity,
    QuoteTick,
    Venue,
)
from nautilus_trader.persistence import ParquetDataCatalog

from trading_system.data.coinbase import INSTRUMENT_ID, load_dataset, make_instrument, sha256
from trading_system.strategies.ema import EmaTrend, EmaTrendConfig


def execution_quotes(rows: list[dict], cost_bps: Decimal) -> list[QuoteTick]:
    if not cost_bps.is_finite() or not 0 <= cost_bps < 10000:
        raise ValueError("Execution cost must be finite and in [0, 10000) bps")
    quotes = []
    for row in rows:
        mid = Decimal(row["open"])
        offset = cost_bps / 10000
        bid = (mid * (1 - offset)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        ask = (mid * (1 + offset)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        timestamp = int(row["start"]) * 1_000_000_000
        quotes.append(
            QuoteTick(
                instrument_id=INSTRUMENT_ID,
                bid_price=Price.from_str(str(bid)),
                ask_price=Price.from_str(str(ask)),
                bid_size=Quantity.from_str("1.00000000"),
                ask_size=Quantity.from_str("1.00000000"),
                ts_event=timestamp,
                ts_init=timestamp,
            )
        )
    return quotes


def equity_report(rows: list[dict], fills: pd.DataFrame, initial_cash: Decimal):
    cash, btc, fees = initial_cash, Decimal(0), Decimal(0)
    trades = []
    for fill in fills.to_dict("records"):
        commission = Decimal(0)
        amounts = fill["commissions"]
        if isinstance(amounts, str):
            amounts = ast.literal_eval(amounts)
        for money in amounts:
            amount, currency = money.rsplit(" ", 1)
            if currency != "USD":
                raise ValueError("Unexpected commission currency")
            commission += Decimal(amount.replace(",", ""))
        trades.append(
            (
                pd.Timestamp(fill["ts_last"]).value,
                Decimal(str(fill["filled_qty"])),
                Decimal(str(fill["avg_px"])),
                fill["side"],
                commission,
            )
        )
    trades.sort(key=lambda trade: trade[0])
    cursor = 0
    records = []
    peak, max_drawdown = initial_cash, Decimal(0)
    for row in rows:
        timestamp = (int(row["start"]) + 3600) * 1_000_000_000 - 1
        while cursor < len(trades) and trades[cursor][0] <= timestamp:
            _, quantity, price, side, commission = trades[cursor]
            signed_qty = quantity if side == "BUY" else -quantity
            cash -= signed_qty * price + commission
            btc += signed_qty
            fees += commission
            cursor += 1
        equity = cash + btc * Decimal(row["close"])
        peak = max(peak, equity)
        drawdown = (peak - equity) / peak
        max_drawdown = max(max_drawdown, drawdown)
        records.append(
            {
                "timestamp": pd.Timestamp(timestamp, unit="ns", tz="UTC").isoformat(),
                "cash_usd": float(cash),
                "btc": float(btc),
                "close_usd": float(row["close"]),
                "equity_usd": float(equity),
                "drawdown_pct": float(drawdown * 100),
            }
        )
    if cursor != len(trades):
        raise ValueError("Fills outside dataset range")
    return pd.DataFrame(records), cash, btc, fees, max_drawdown


def run_historical(
    dataset: Path,
    output: Path,
    fast: int = 20,
    slow: int = 50,
    size: Decimal = Decimal("0.01"),
    fee_bps: Decimal = Decimal("60"),
    execution_bps: Decimal = Decimal("5"),
) -> dict:
    if not fee_bps.is_finite() or not 0 <= fee_bps < 10000:
        raise ValueError("Fee must be finite and in [0, 10000) bps")
    manifest, rows, product = load_dataset(dataset)
    strategy = EmaTrend(EmaTrendConfig(fast=fast, slow=slow, size=size))
    if len(rows) <= slow:
        raise ValueError("Dataset must contain more bars than the slow EMA period")
    if size > 1 or size % Decimal(product["base_increment"]):
        raise ValueError("Size must fit the BTC increment and be at most 1 BTC")
    instrument = make_instrument(product)
    catalog = ParquetDataCatalog(str((dataset / "catalog").resolve()))
    bars = catalog.query_bars(identifiers=[str(INSTRUMENT_ID)])
    if len(bars) != len(rows):
        raise ValueError("Catalog and normalized candle counts differ")
    initial_cash = Decimal("10000")
    usd = Currency.from_str("USD")
    engine = BacktestEngine(
        config=BacktestEngineConfig(logging=LoggerConfig(stdout_level=LogLevel.ERROR))
    )
    try:
        engine.add_venue(
            venue=Venue("COINBASE"),
            oms_type=OmsType.NETTING,
            account_type=AccountType.CASH,
            starting_balances=[Money(initial_cash, usd)],
            base_currency=None,
            fee_model=MakerTakerFeeModel(maker_rate=fee_bps / 10000, taker_rate=fee_bps / 10000),
            bar_execution=False,
            trade_execution=False,
        )
        engine.add_instrument(instrument)
        engine.add_data(execution_quotes(rows, execution_bps))
        engine.add_data(bars)
        engine.add_strategy(strategy)
        engine.run()
        fills = engine.generate_order_fills_report()
        orders = engine.generate_orders_report()
        if len(orders) and not orders["status"].eq("FILLED").all():
            raise RuntimeError("Some orders did not fill; inspect sizing and cash assumptions")
        positions = engine.generate_positions_report()
        account = engine.generate_account_report(venue=Venue("COINBASE"))
        equity, cash, btc, fees, drawdown = equity_report(rows, fills, initial_cash)
        # Independent ledger must agree with the engine's cash and inventory.
        balances = account.groupby("currency", sort=False).tail(1).set_index("currency")
        engine_cash = Decimal(str(balances.loc["USD", "total"]).replace(",", ""))
        engine_btc = (
            Decimal(str(balances.loc["BTC", "total"]).replace(",", ""))
            if "BTC" in balances.index
            else Decimal(0)
        )
        if abs(engine_cash - cash) > Decimal("0.01") or engine_btc != btc:
            raise RuntimeError(
                f"Accounting mismatch: {engine_cash=}, {cash=}, {engine_btc=}, {btc=}"
            )
        final_equity = cash + btc * Decimal(rows[-1]["close"])
        summary = {
            "source": manifest["source"],
            "dataset_manifest_sha256": sha256(dataset / "manifest.json"),
            "nautilus_version": version("nautilus_trader"),
            "code_sha256": {
                "runner": sha256(Path(__file__)),
                "strategy": sha256(Path(__file__).parents[1] / "strategies" / "ema.py"),
                "data_loader": sha256(Path(__file__).parents[1] / "data" / "coinbase.py"),
            },
            "start_utc": pd.Timestamp(manifest["start_unix"], unit="s", tz="UTC").isoformat(),
            "end_utc_exclusive": pd.Timestamp(
                manifest["end_unix_exclusive"], unit="s", tz="UTC"
            ).isoformat(),
            "bars": len(bars),
            "strategy": "long-only EMA trend",
            "fast_period": fast,
            "slow_period": slow,
            "trade_size_btc": str(size),
            "taker_fee_bps": str(fee_bps),
            "execution_cost_bps_per_side": str(execution_bps),
            "execution": "modeled next-open quotes; candle execution disabled",
            "starting_equity_usd": float(initial_cash),
            "ending_equity_usd": float(final_equity),
            "net_pnl_usd": float(final_equity - initial_cash),
            "return_pct": float((final_equity / initial_cash - 1) * 100),
            "max_hourly_close_drawdown_pct": float(drawdown * 100),
            "fills": len(fills),
            "sell_fills": int(fills["side"].eq("SELL").sum()) if len(fills) else 0,
            "fees_usd": float(fees),
            "ending_cash_usd": float(cash),
            "ending_btc": float(btc),
            "accounting_reconciled": True,
            "end_position_policy": "mark remaining BTC to final close; no forced liquidation",
            "limitations": [
                "Hourly OHLCV only; no historical order book, spread or queue data",
                "Fixed assumed fees and execution costs; not account-specific",
                "Current instrument increments; not historical point-in-time metadata",
                "Single illustrative in-sample month, not evidence of strategy profitability",
            ],
        }
        output.mkdir(parents=True, exist_ok=True)
        for name, frame in {
            "fills": fills,
            "orders": orders,
            "positions": positions,
            "account": account,
            "equity": equity,
            "signals": pd.DataFrame(strategy.signals),
        }.items():
            frame.to_csv(output / f"{name}.csv", index=name not in ("equity", "signals"))
        (output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
        return summary
    finally:
        engine.dispose()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=Path("data/coinbase/btc-usd-2025-01-1h"))
    parser.add_argument("--output", type=Path, default=Path("reports/coinbase-2025-01-ema"))
    parser.add_argument("--fast", type=int, default=20)
    parser.add_argument("--slow", type=int, default=50)
    parser.add_argument("--size", type=Decimal, default=Decimal("0.01"))
    parser.add_argument("--fee-bps", type=Decimal, default=Decimal("60"))
    parser.add_argument("--execution-bps", type=Decimal, default=Decimal("5"))
    args = parser.parse_args(argv)
    print(
        json.dumps(
            run_historical(
                args.dataset,
                args.output,
                args.fast,
                args.slow,
                args.size,
                args.fee_bps,
                args.execution_bps,
            ),
            indent=2,
        )
    )
    print(f"Reports: {args.output.resolve()}")
