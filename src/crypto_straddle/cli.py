"""Command line: ``straddle record | backtest | paper | list``."""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from crypto_straddle.apps import backtest, paper_trade, record
from crypto_straddle.data import LiveFeed, RecordingSource
from crypto_straddle.engine import EVENTS_FILE, RunResult
from crypto_straddle.execution import BrokerConfig, HedgeConfig
from crypto_straddle.products import PRODUCTS, make_product
from crypto_straddle.strategies import STRATEGIES, make_strategy
from crypto_straddle.venues import VENUES, costs_for, make_venue


def _stamp() -> str:
    return datetime.now(tz=timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _iso_to_ts(value: str | None) -> float | None:
    return (
        None
        if value is None
        else datetime.fromisoformat(value).replace(tzinfo=timezone.utc).timestamp()
    )


def _feed(args: argparse.Namespace, *, perpetual: bool) -> LiveFeed:
    return LiveFeed(
        make_venue(args.venue),
        make_product(args.product),
        underlying=args.underlying,
        include_perpetual=perpetual,
    )


def _hedge(args: argparse.Namespace, **overrides: Any) -> HedgeConfig | None:
    if not args.delta_hedge:
        if args.hedge_band is not None:
            raise ValueError("--hedge-band needs --delta-hedge")
        return None
    band = args.hedge_band if args.hedge_band is not None else HedgeConfig.band
    return HedgeConfig(band=band, **overrides)


def _print_summary(result: RunResult) -> None:
    report = result.report()
    m = report["metrics"]
    sharpe = "n/a" if m["sharpe"] is None else f"{m['sharpe']:.2f}"
    print(
        f"{report['strategy']}: {report['snapshots']} snapshots, {report['trades']} trades, "
        f"PnL {m['pnl']:+.2f} ({m['return_pct']:+.2f}%), fees {report['fees_paid']:.2f}, "
        f"max DD {m['max_drawdown_pct']:.2f}%, Sharpe {sharpe}"
    )
    if (h := report.get("hedge")) is not None:
        print(
            f"options {h['option_pnl']:+.2f}, hedge {h['pnl']:+.2f} (price {h['price_pnl']:+.2f}, "
            f"funding {h['funding']:+.2f}, fees {-h['fees_paid']:+.2f}), {h['trades']} hedge trades"
        )
        if h["price_source"] == "spot_proxy":
            print(
                "note: no perpetual quotes in this recording; hedged at spot with an assumed "
                f"{h['proxy_half_spread_bps']:g} bps half spread and no funding"
            )


def cmd_record(args: argparse.Namespace) -> int:
    path = (
        args.out
        or Path("data") / args.venue / f"{args.underlying.lower()}_{args.product}_{_stamp()}.jsonl"
    )
    feed = _feed(args, perpetual=args.perp)
    try:
        stats = record(feed, minutes=args.minutes, path=path, interval=args.interval)
    finally:
        feed.close()
    print(
        f"recorded {stats.snapshots} snapshots to {path} ({stats.errors} errors, {stats.empty} empty polls)"
    )
    return 1 if stats.stopped_early else 0


def cmd_backtest(args: argparse.Namespace) -> int:
    source = RecordingSource(args.data, start=_iso_to_ts(args.start), end=_iso_to_ts(args.end))
    # Validate before opening a result log or using the first snapshot's fee model.
    identity = None
    has_perp = False
    for snap in source:
        if args.venue is not None and snap.venue != args.venue:
            raise ValueError(f"recording venue {snap.venue!r} does not match {args.venue!r}")
        current = (snap.venue, snap.underlying, snap.package.kind)
        if identity is not None and current != identity:
            raise ValueError("one backtest must use one venue, underlying and product kind")
        identity = current
        has_perp = has_perp or snap.perp is not None
    hedge = _hedge(args, use_spot_proxy=not has_perp)
    config = None
    if args.capital is not None or args.band is not None:
        first = next(iter(source))
        config = BrokerConfig(
            capital=args.capital if args.capital is not None else BrokerConfig.capital,
            rebalance_band=args.band if args.band is not None else BrokerConfig.rebalance_band,
            costs=costs_for(first.venue),
        )
    out = args.out or Path("runs") / f"backtest_{args.strategy}_{_stamp()}"
    result = backtest(
        source, make_strategy(args.strategy), config, events_path=out / EVENTS_FILE, hedge=hedge
    )
    result.extra["data"] = [str(p) for p in args.data]
    result.save(out)
    _print_summary(result)
    print(f"saved to {out}")
    return 0


def cmd_paper(args: argparse.Namespace) -> int:
    out = args.out or Path("runs") / f"paper_{args.venue}_{args.product}_{args.strategy}_{_stamp()}"
    config = BrokerConfig(
        capital=args.capital if args.capital is not None else BrokerConfig.capital,
        rebalance_band=args.band if args.band is not None else BrokerConfig.rebalance_band,
    )
    hedge = _hedge(args)
    feed = _feed(args, perpetual=hedge is not None)
    try:
        result, stats = paper_trade(
            feed,
            make_strategy(args.strategy),
            minutes=args.minutes,
            out_dir=out,
            interval=args.interval,
            config=config,
            hedge=hedge,
        )
    finally:
        feed.close()
    if result is None:
        print(f"no snapshots collected; last error: {stats.last_error}", file=sys.stderr)
        return 1
    _print_summary(result)
    print(f"saved to {out}")
    if stats.stopped_early:
        print(
            f"feed stopped early after repeated errors ({stats.last_error}); partial results saved",
            file=sys.stderr,
        )
        return 1
    return 0


def cmd_dashboard(args: argparse.Namespace) -> int:
    from crypto_straddle.dashboard import serve

    serve(args.runs, host=args.host, port=args.port, open_browser=not args.no_browser)
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    print("venues:    ", ", ".join(sorted(VENUES)))
    print("products:  ", ", ".join(sorted(PRODUCTS)))
    print("strategies:", ", ".join(sorted(STRATEGIES)))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="straddle", description="Record, backtest and paper-trade option packages."
    )
    parser.add_argument("-v", "--verbose", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)

    def market_args(p: argparse.ArgumentParser) -> None:
        p.add_argument("--venue", choices=sorted(VENUES), default="derive")
        p.add_argument("--product", choices=sorted(PRODUCTS), default="strangle")
        p.add_argument("--underlying", default="BTC")
        p.add_argument("--interval", type=float, default=1.0, help="seconds between polls")

    def trading_args(p: argparse.ArgumentParser) -> None:
        p.add_argument("--strategy", choices=sorted(STRATEGIES), default="vol-gap")
        p.add_argument(
            "--capital", type=float, help=f"starting capital (default {BrokerConfig.capital:g})"
        )
        p.add_argument(
            "--band",
            type=float,
            help=f"rebalance band, share of position (default {BrokerConfig.rebalance_band:g})",
        )
        p.add_argument(
            "--delta-hedge",
            action="store_true",
            help="offset the options' delta with a simulated perpetual position (default off)",
        )
        p.add_argument(
            "--hedge-band",
            type=float,
            help="net delta allowed per option contract before re-hedging "
            f"(default {HedgeConfig.band:g})",
        )
        p.add_argument("--out", "--output", dest="out", type=Path)

    rec = sub.add_parser("record", help="save live snapshots for later backtests")
    market_args(rec)
    rec.add_argument("--minutes", type=float, default=10.0)
    rec.add_argument("--out", type=Path)
    rec.add_argument(
        "--perp", action="store_true", help="also record the perpetual, for hedged backtests"
    )
    rec.set_defaults(func=cmd_record)

    bt = sub.add_parser("backtest", help="run a strategy over recorded or historical data")
    bt.add_argument(
        "--data", type=Path, nargs="+", required=True, help="recording files and/or folders"
    )
    bt.add_argument("--venue", help="require recordings from this venue")
    bt.add_argument("--start", help="ISO time (UTC), e.g. 2026-12-01T00:00")
    bt.add_argument("--end", help="ISO time (UTC)")
    trading_args(bt)
    bt.set_defaults(func=cmd_backtest)

    pp = sub.add_parser("paper", help="paper-trade on live data")
    market_args(pp)
    pp.add_argument("--minutes", type=float, default=60.0)
    trading_args(pp)
    pp.set_defaults(func=cmd_paper)

    db = sub.add_parser("dashboard", help="open the web dashboard for live and past runs")
    db.add_argument("--runs", type=Path, default=Path("runs"), help="folder containing run outputs")
    db.add_argument("--host", default="127.0.0.1")
    db.add_argument("--port", type=int, default=8050)
    db.add_argument("--no-browser", action="store_true", help="don't open a browser tab")
    db.set_defaults(func=cmd_dashboard)

    ls = sub.add_parser("list", help="show available venues, products and strategies")
    ls.set_defaults(func=cmd_list)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(
        level=logging.INFO if args.verbose else logging.WARNING,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
