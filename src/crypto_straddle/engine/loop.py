"""The event loop shared by backtests and live paper trading."""

from __future__ import annotations

from collections.abc import Iterable

from crypto_straddle.core import Snapshot
from crypto_straddle.engine.events import EventSink, fill_event, tick_event
from crypto_straddle.engine.metrics import summarize
from crypto_straddle.engine.results import RunResult
from crypto_straddle.execution import BrokerConfig, PaperBroker
from crypto_straddle.strategies import Context, Strategy

REALIZED_VOL_WINDOW = 900.0  # seconds, for the event log's market view (not strategy logic)


def run(
    snapshots: Iterable[Snapshot],
    strategy: Strategy,
    config: BrokerConfig = BrokerConfig(),
    events: EventSink | None = None,
) -> RunResult:
    """Feed snapshots to a strategy and fill its decisions on the paper broker.

    A decision made on one snapshot is filled on the *next* one, so a strategy never
    trades at prices it had no time to react to. ``snapshots`` can be a list, a
    historical source, or a live stream: the loop is identical for all three.
    While a position is open, the strategy, equity and event log all see the package that is
    held, not the one the product would select now.
    If ``events`` is given, every step, fill and the final result are emitted to it.
    """
    broker = PaperBroker(config)
    context = Context()
    result = RunResult(strategy=strategy.name, config=config)
    pending = None
    last: Snapshot | None = None
    reported_fills = 0
    for snap in snapshots:
        broker.sync(snap)
        if pending is not None:
            broker.rebalance(snap, pending)
        snap = broker.view(snap)
        context.update(snap, broker.position)
        equity = broker.equity(snap)
        result.times.append(snap.ts)
        result.equity.append(equity)
        result.positions.append(broker.position)
        result.package_ids.append(snap.package.id)
        pending = strategy.decide(snap, context)
        last = snap
        if events is not None:
            for fill in broker.fills[reported_fills:]:
                events.emit(fill_event(fill))
            reported_fills = len(broker.fills)
            rv = context.spot_history.realized_vol(REALIZED_VOL_WINDOW)
            events.emit(
                tick_event(
                    snap, position=broker.position, equity=equity, decision=pending, realized_vol=rv
                )
            )
    if last is None:
        raise ValueError("no snapshots to run on")
    broker.close_all(last)
    result.equity[-1] = broker.cash
    result.positions[-1] = broker.position
    result.fills = broker.fills
    result.stats = broker.stats
    result.fees_paid = broker.fees_paid
    result.metrics = summarize(result.times, result.equity, config.capital)
    if events is not None:
        for fill in broker.fills[reported_fills:]:
            events.emit(fill_event(fill))
        events.emit(
            {
                "type": "end",
                "ts": last.ts,
                "equity": broker.cash,
                "metrics": result.metrics,
                "fees_paid": broker.fees_paid,
                "trades": len(broker.fills),
            }
        )
    return result
