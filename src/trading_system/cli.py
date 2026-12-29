"""One command for the spot and options research engines."""

import argparse
from datetime import UTC, datetime
from pathlib import Path

from trading_system.catalog import strategy_catalog


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="trading", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="show supported strategies, exchanges and modes")
    commands.add_parser("doctor", help="check installed engine bindings offline")
    # Engine-specific flags are forwarded verbatim, including --help.
    for name in ("backtest", "walk-forward", "paper"):
        child = commands.add_parser(name, add_help=False, help=f"{name} a selected strategy")
        child.add_argument("--strategy", required=True, help="run 'trading list' for choices")
        child.add_argument("--venue", required=True)
    for name in ("record", "download", "dashboard"):
        child = commands.add_parser(name, add_help=False)
        if name in ("record", "download"):
            child.add_argument("--venue", required=True)
    return parser


def _options(argv: list[str]) -> int:
    from crypto_straddle.cli import main as options_main

    return options_main(argv)


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args, remaining = parser.parse_known_args(argv)
    catalog = strategy_catalog()
    if args.command in ("list", "doctor"):
        if remaining:
            parser.error(f"unrecognized arguments: {' '.join(remaining)}")
        if args.command == "list":
            print(f"{'STRATEGY':<16} {'ENGINE':<12} {'EXCHANGES':<20} MODES")
            for spec in catalog.values():
                print(
                    f"{spec.name:<16} {spec.engine:<12} "
                    f"{','.join(spec.venues):<20} {','.join(spec.modes)}"
                )
            print("dYdX: engine binding installed; no runnable strategy/feed configured.")
            return 0
        from trading_system.doctor import main as doctor_main

        doctor_main()
        return 0
    if args.command == "dashboard":
        return _options(["dashboard", *remaining])
    if args.command == "download":
        if args.venue != "coinbase":
            parser.error("historical candle download currently supports only coinbase")
        from trading_system.data.coinbase import main as download_main

        download_main(remaining)
        return 0
    if args.command == "record":
        from crypto_straddle.venues import VENUES

        if args.venue not in VENUES:
            parser.error(f"record supports options venues only: {', '.join(sorted(VENUES))}")
        return _options(["record", "--venue", args.venue, *remaining])
    spec = catalog.get(args.strategy)
    if spec is None:
        parser.error(f"unknown strategy {args.strategy!r}; choose from {', '.join(catalog)}")
    if args.venue not in spec.venues:
        parser.error(f"{spec.name} supports exchanges: {', '.join(spec.venues)}")
    if args.command not in spec.modes:
        parser.error(f"{spec.name} supports modes: {', '.join(spec.modes)}")
    if spec.engine == "options":
        # Backtests derive their exchange and product from the recording itself.
        if args.command in ("backtest", "walk-forward"):
            return _options(
                [
                    args.command,
                    "--strategy",
                    spec.name,
                    "--venue",
                    args.venue,
                    *remaining,
                ]
            )
        return _options(
            [
                "paper",
                "--strategy",
                spec.name,
                "--venue",
                args.venue,
                *remaining,
            ]
        )
    from trading_system.runners.historical import main as historical_main

    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    historical_main(
        [
            "--output",
            str(Path("reports") / f"{spec.name}_{args.venue}_{stamp}"),
            *remaining,
        ]
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
