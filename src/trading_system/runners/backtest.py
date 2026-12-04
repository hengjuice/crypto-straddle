"""Deterministic synthetic BTC spot smoke test; no exchange connection."""

import argparse
import json
from decimal import Decimal
from pathlib import Path

from nautilus_trader.backtest import BacktestEngine
from nautilus_trader.common import LogLevel
from nautilus_trader.config import BacktestEngineConfig, LoggerConfig
from nautilus_trader.execution import MakerTakerFeeModel
from nautilus_trader.model import (
    AccountType,
    Bar,
    BarType,
    Currency,
    CurrencyPair,
    InstrumentId,
    Money,
    OmsType,
    OrderSide,
    Price,
    Quantity,
    Symbol,
    Venue,
)
from nautilus_trader.trading import Strategy

INSTRUMENT_ID = InstrumentId.from_str("BTC-USD.SIM")
BAR_TYPE = BarType.from_str("BTC-USD.SIM-1-MINUTE-LAST-EXTERNAL")


class InstallationSmokeStrategy(Strategy):
    """Buy once and sell once to exercise the engine, not an investment strategy."""

    def __init__(self) -> None:
        super().__init__()
        self.bars_seen = 0

    def on_start(self) -> None:
        self.subscribe_bars(BAR_TYPE)

    def on_bar(self, bar: Bar) -> None:
        self.bars_seen += 1
        if self.bars_seen not in (2, 8):
            return
        side = OrderSide.BUY if self.bars_seen == 2 else OrderSide.SELL
        self.submit_order(
            self.order_factory.market(INSTRUMENT_ID, side, Quantity.from_str("0.001"))
        )


def run_backtest(output_dir: Path) -> dict[str, object]:
    usd = Currency.from_str("USD")
    instrument = CurrencyPair(
        instrument_id=INSTRUMENT_ID,
        raw_symbol=Symbol("BTC-USD"),
        base_currency=Currency.from_str("BTC"),
        quote_currency=usd,
        price_precision=2,
        size_precision=8,
        price_increment=Price.from_str("0.01"),
        size_increment=Quantity.from_str("0.00000001"),
        ts_event=0,
        ts_init=0,
    )
    bars = []
    for index in range(12):
        timestamp = 1_735_689_600_000_000_000 + (index + 1) * 60_000_000_000
        price = Price.from_str(f"{90000 + index * 100}.00")
        bars.append(
            Bar(
                bar_type=BAR_TYPE,
                open=price,
                high=price,
                low=price,
                close=price,
                volume=Quantity.from_str("1.00000000"),
                ts_event=timestamp,
                ts_init=timestamp,
            )
        )

    engine = BacktestEngine(
        config=BacktestEngineConfig(logging=LoggerConfig(stdout_level=LogLevel.ERROR))
    )
    try:
        engine.add_venue(
            venue=Venue("SIM"),
            oms_type=OmsType.NETTING,
            account_type=AccountType.CASH,
            starting_balances=[Money(10_000, usd)],
            base_currency=None,
            fee_model=MakerTakerFeeModel(maker_rate=Decimal("0"), taker_rate=Decimal("0")),
        )
        engine.add_instrument(instrument)
        engine.add_data(bars)
        strategy = InstallationSmokeStrategy()
        engine.add_strategy(strategy)
        engine.run()
        fills = engine.generate_order_fills_report()
        positions = engine.generate_positions_report()
        account = engine.generate_account_report(venue=Venue("SIM"))
        summary = {
            "dataset": "synthetic BTC-USD; not Coinbase or dYdX history",
            "venue": "SIM",
            "bars_processed": strategy.bars_seen,
            "fills": len(fills),
            "positions": len(positions),
            "flat_at_end": engine.portfolio.is_net_flat(INSTRUMENT_ID),
            "fees": "zero; installation test only",
        }
        if summary["fills"] != 2 or not summary["flat_at_end"]:
            raise RuntimeError(f"Smoke backtest failed: {summary}")
        output_dir.mkdir(parents=True, exist_ok=True)
        fills.to_csv(output_dir / "fills.csv")
        positions.to_csv(output_dir / "positions.csv")
        account.to_csv(output_dir / "account.csv")
        (output_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
        return summary
    finally:
        engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("reports/smoke"))
    args = parser.parse_args()
    print(json.dumps(run_backtest(args.output), indent=2))
    print(f"Reports: {args.output.resolve()}")
