"""Long-only EMA signal with execution deferred to the next quote."""

from decimal import Decimal

from nautilus_trader.config import StrategyConfig
from nautilus_trader.indicators import ExponentialMovingAverage
from nautilus_trader.model import Bar, OrderSide, QuoteTick
from nautilus_trader.trading import Strategy

from trading_system.data.coinbase import BAR_TYPE, INSTRUMENT_ID


class EmaTrendConfig(StrategyConfig):
    def __init__(self, *, fast: int = 20, slow: int = 50, size: Decimal = Decimal("0.01")):
        if not 0 < fast < slow:
            raise ValueError("EMA periods must satisfy 0 < fast < slow")
        if not size.is_finite() or size <= 0:
            raise ValueError("Trade size must be positive and finite")
        super().__init__()
        self.fast = fast
        self.slow = slow
        self.size = size


class EmaTrend(Strategy):
    def __init__(self, config: EmaTrendConfig) -> None:
        super().__init__(config)
        self.fast = ExponentialMovingAverage(config.fast)
        self.slow = ExponentialMovingAverage(config.slow)
        self.size = config.size
        self.pending_long: bool | None = None
        self.signals: list[dict] = []
        self.bars_seen = 0

    def on_start(self) -> None:
        self.subscribe_bars(BAR_TYPE)
        self.subscribe_quotes(INSTRUMENT_ID)

    def on_bar(self, bar: Bar) -> None:
        self.bars_seen += 1
        close = float(str(bar.close))
        self.fast.update_raw(close)
        self.slow.update_raw(close)
        if not self.slow.initialized:
            return
        self.pending_long = self.fast.value > self.slow.value
        self.signals.append(
            {
                "ts_signal": bar.ts_init,
                "fast_ema": self.fast.value,
                "slow_ema": self.slow.value,
                "target_long": self.pending_long,
            }
        )

    def on_quote(self, quote: QuoteTick) -> None:
        if self.pending_long is None:
            return
        target_long, self.pending_long = self.pending_long, None
        flat = self.portfolio.is_net_flat(INSTRUMENT_ID)
        if target_long and flat:
            instrument = self.cache.instrument(INSTRUMENT_ID)
            self.submit_order(
                self.order_factory.market(
                    INSTRUMENT_ID, OrderSide.BUY, instrument.make_qty(self.size)
                )
            )
        elif not target_long and not flat:
            self.close_all_positions(INSTRUMENT_ID)
