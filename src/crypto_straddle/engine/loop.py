"""The event loop shared by backtests and live paper trading."""

from __future__ import annotations

from collections.abc import Iterable

from crypto_straddle.core import Snapshot
from crypto_straddle.engine.events import EventSink, fill_event, hedge_fill_event, tick_event
from crypto_straddle.engine.metrics import summarize
from crypto_straddle.engine.results import RunResult
from crypto_straddle.execution import BrokerConfig, DeltaHedger, HedgeConfig, PaperBroker
from crypto_straddle.strategies import Context, Strategy

REALIZED_VOL_WINDOW = 900.0  # seconds, for the event log's market view (not strategy logic)


def run(
    snapshots: Iterable[Snapshot],
    strategy: Strategy,
    config: BrokerConfig = BrokerConfig(),
    events: EventSink | None = None,
    hedge: HedgeConfig | None = None,
) -> RunResult:
    """Feed snapshots to a strategy and fill its decisions on the paper broker.

    A decision made on one snapshot is filled on the *next* one, so a strategy never
    trades at prices it had no time to react to. ``snapshots`` can be a list, a
    historical source, or a live stream: the loop is identical for all three.
    If ``events`` is given, every step, fill and the final result are emitted to it.
    With ``hedge``, a paper perpetual position offsets the options' delta. It follows the same
    next-snapshot rule, and equity becomes option equity plus hedge profit.
    """
    broker = PaperBroker(config)
    hedger = DeltaHedger(hedge) if hedge is not None else None
    context = Context()
    result = RunResult(strategy=strategy.name, config=config)
    pending = None
    last: Snapshot | None = None
    reported_fills = 0
    reported_hedges = 0
    for snap in snapshots:
        if hedger is not None:
            hedger.on_snapshot(snap)
        broker.sync(snap)
        if pending is not None:
            broker.rebalance(snap, pending)
        context.update(snap, broker.position)
        equity = broker.equity(snap)
        if hedger is not None:
            hedger.decide(broker)
            equity += hedger.pnl
            result.hedge_pnl.append(hedger.pnl)
            result.hedge_positions.append(hedger.position)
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
            tick = tick_event(
                snap, position=broker.position, equity=equity, decision=pending, realized_vol=rv
            )
            if hedger is not None:
                for hedge_fill in hedger.fills[reported_hedges:]:
                    events.emit(hedge_fill_event(hedge_fill))
                reported_hedges = len(hedger.fills)
                tick["hedge"] = {
                    "position": hedger.position,
                    "pnl": hedger.pnl,
                    "net_delta": hedger.net_delta(broker),
                }
            events.emit(tick)
    if last is None:
        raise ValueError("no snapshots to run on")
    broker.close_all(last)
    final_equity = broker.cash
    if hedger is not None:
        hedger.close_all(last.ts)
        final_equity += hedger.pnl
        result.hedge_pnl[-1] = hedger.pnl
        result.hedge_positions[-1] = hedger.position
        result.hedge_fills = hedger.fills
        result.hedge = {"option_pnl": broker.cash - config.capital, **hedger.report()}
    result.equity[-1] = final_equity
    result.positions[-1] = broker.position
    result.fills = broker.fills
    result.stats = broker.stats
    result.fees_paid = broker.fees_paid
    result.metrics = summarize(result.times, result.equity, config.capital)
    if events is not None:
        for fill in broker.fills[reported_fills:]:
            events.emit(fill_event(fill))
        end = {
            "type": "end",
            "ts": last.ts,
            "equity": final_equity,
            "metrics": result.metrics,
            "fees_paid": broker.fees_paid,
            "trades": len(broker.fills),
        }
        if hedger is not None:
            for hedge_fill in hedger.fills[reported_hedges:]:
                events.emit(hedge_fill_event(hedge_fill))
            end["hedge"] = result.hedge
        events.emit(end)
    return result
