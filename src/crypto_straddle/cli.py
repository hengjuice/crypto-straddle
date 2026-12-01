"""Command line: ``straddle record | backtest | paper``."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from crypto_straddle.broker import BrokerConfig
from crypto_straddle.derive import DeriveClient
from crypto_straddle.engine import run
from crypto_straddle.feed import LiveFeed, StreamStats, load_snapshots, stream
from crypto_straddle.strategy import STRATEGIES, make_strategy


def _stamp() -> str:
    return datetime.now(tz=timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _broker_config(args: argparse.Namespace) -> BrokerConfig:
    return BrokerConfig(capital=args.capital, rebalance_band=args.band)


def _print_summary(report: dict) -> None:
    m = report["metrics"]
    sharpe = "n/a" if m["sharpe"] is None else f"{m['sharpe']:.2f}"
    print(
        f"{report['strategy']}: {report['snapshots']} snapshots, {report['trades']} trades, "
        f"PnL {m['pnl']:+.2f} ({m['return_pct']:+.2f}%), fees {report['fees_paid']:.2f}, "
        f"max DD {m['max_drawdown_pct']:.2f}%, Sharpe {sharpe}"
    )


def cmd_record(args: argparse.Namespace) -> int:
    out = args.out or Path("data") / f"btc_{_stamp()}.jsonl"
    stats = StreamStats()
    feed = LiveFeed(DeriveClient())
    for _ in stream(feed, seconds=args.minutes * 60, interval=args.interval, save_to=out, stats=stats):
        pass
    print(f"recorded {stats.snapshots} snapshots to {out} ({stats.errors} errors, {stats.empty} empty polls)")
    return 1 if stats.stopped_early else 0


def cmd_backtest(args: argparse.Namespace) -> int:
    snapshots = load_snapshots(args.data)
    result = run(snapshots, make_strategy(args.strategy), _broker_config(args))
    result.extra["data"] = str(args.data)
    out = args.out or Path("runs") / f"backtest_{args.strategy}_{_stamp()}"
    result.save(out)
    _print_summary(result.report())
    print(f"saved to {out}")
    return 0


def cmd_paper(args: argparse.Namespace) -> int:
    out = args.out or Path("runs") / f"paper_{args.strategy}_{_stamp()}"
    stats = StreamStats()
    feed = LiveFeed(DeriveClient())
    snapshots = stream(feed, seconds=args.minutes * 60, interval=args.interval, save_to=out / "snapshots.jsonl", stats=stats)
    try:
        result = run(snapshots, make_strategy(args.strategy), _broker_config(args))
    except ValueError:
        print(f"no snapshots collected; last error: {stats.last_error}", file=sys.stderr)
        return 1
    result.extra["feed"] = asdict(stats)
    result.save(out)
    _print_summary(result.report())
    print(f"saved to {out}")
    if stats.stopped_early:
        print(f"feed stopped early after repeated errors ({stats.last_error}); partial results saved", file=sys.stderr)
        return 1
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="straddle", description=__doc__)
    parser.add_argument("-v", "--verbose", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)

    rec = sub.add_parser("record", help="save live snapshots to a JSON lines file")
    rec.add_argument("--minutes", type=float, default=10.0)
    rec.add_argument("--interval", type=float, default=1.0, help="seconds between polls")
    rec.add_argument("--out", type=Path)
    rec.set_defaults(func=cmd_record)

    for name, func, helptext in (
        ("backtest", cmd_backtest, "run a strategy over a recording"),
        ("paper", cmd_paper, "paper-trade live, recording as it goes"),
    ):
        p = sub.add_parser(name, help=helptext)
        p.add_argument("--strategy", choices=sorted(STRATEGIES), default="vol-gap")
        p.add_argument("--capital", type=float, default=10_000.0)
        p.add_argument("--band", type=float, default=0.2, help="rebalance band, share of position")
        p.add_argument("--out", type=Path)
        if name == "backtest":
            p.add_argument("--data", type=Path, required=True)
        else:
            p.add_argument("--minutes", type=float, default=60.0)
            p.add_argument("--interval", type=float, default=1.0)
        p.set_defaults(func=func)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING, format="%(asctime)s %(levelname)s %(message)s")
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
