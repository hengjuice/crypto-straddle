# Trading system

Local crypto research built on NautilusTrader. Initial venue targets are Coinbase
Advanced Trade (BTC-USD spot) and dYdX v4 (BTC perpetuals). Historical Coinbase
Exchange candle downloads are implemented; neither live trading adapter is connected yet.

## Versions

- CPython 3.13 (development machine: 3.13.15).
- NautilusTrader **2.0.0rc10**, pinned exactly; all resolved dependencies are in `uv.lock`.
- `uv` manages an isolated `.venv`; no Rust build is needed for the prebuilt wheel.

The current upstream documentation describes v2, while a plain installation can select
stable v1 with a different API. This project deliberately uses v2 for local research.
The release candidate is not approved here for trading real capital.

## Run locally

Open PowerShell in this directory:

```powershell
uv --cache-dir .uv-cache sync --locked
uv --cache-dir .uv-cache run --locked trading-doctor
uv --cache-dir .uv-cache run --locked trading-backtest
uv --cache-dir .uv-cache run --locked pytest
uv --cache-dir .uv-cache run --locked ruff check .
```

The same commands work on Linux. No environment activation is required. In an editor,
select `.venv/Scripts/python.exe` on Windows or `.venv/bin/python` on Linux.
Use `uv` rather than the bare `python` command, which may select a different installation.

`trading-doctor` verifies the engine and both adapter imports. It does not check API
access, credentials, account eligibility or live connectivity.

`trading-backtest` runs twelve synthetic BTC-USD minute bars on a simulated cash venue.
It buys 0.001 BTC once, sells it once, checks for two fills and a flat final position,
and writes `reports/smoke/{summary.json,fills.csv,positions.csv,account.csv}`.
Run it with `--output reports/another-run` to retain a separate result.
This is an installation test with zero fees and simplified fills, not real historical
market data or a strategy performance evaluation.

## Coinbase historical backtest

Download January 2025 BTC-USD hourly candles once, then run from the saved dataset:

```powershell
uv --cache-dir .uv-cache run --locked trading-download
uv --cache-dir .uv-cache run --locked trading-historical
```

The default dataset is already downloaded on the development machine. Skip the first
command when `data/coinbase/btc-usd-2025-01-1h/manifest.json` exists. The downloader refuses
to overwrite an existing dataset. Subsequent backtests work offline.

For a different interval, supply UTC dates (end exclusive) and a new output directory:

```powershell
uv --cache-dir .uv-cache run --locked trading-download --start 2025-02-01 --end 2025-03-01 --output data/coinbase/btc-usd-2025-02-1h
uv --cache-dir .uv-cache run --locked trading-historical --dataset data/coinbase/btc-usd-2025-02-1h --output reports/coinbase-2025-02-ema
```

Data comes from the credential-free **Coinbase Exchange public REST API**, separately
from the Nautilus Coinbase Advanced Trade adapter. Requests are paginated below the
300-candle limit. The downloader saves original JSON responses, a product metadata
snapshot, sorted normalized CSV, Nautilus Parquet bars and instrument definitions,
and a manifest with SHA-256 checksums. It rejects missing hours, conflicting duplicates
and invalid OHLCV; it does not silently fill gaps. Hourly boundaries are required.

The example strategy holds either cash or **0.01 BTC**, using fast/slow EMAs of 20/50
completed hourly closes. After a 50-bar warmup, fast above slow targets a long position;
otherwise it targets cash. There is no shorting, leverage or compounding of position size.
No pre-period warmup data is fetched.

Coinbase timestamps denote candle opens. Catalog bars are timestamped at the end of
their hour. Signals are evaluated then and orders are submitted on the next opening
quote, never at the close used to make the decision. These quotes are **modeled from
the following candle's open**, not observed historical quotes. The venue has candle
execution disabled so its OHLC path cannot fill these orders. The model assumes no
additional signal or network latency and ample liquidity for the fixed order size.

Default costs are **60 bps (0.60%) taker fees per fill** and **5 bps adverse execution
cost per side**, combining spread and slippage. These are explicit illustrative
assumptions, not a fetched fee tier. Buy quotes are open x 1.0005 and sell quotes are
open x 0.9995, rounded to cents. Change them with `--fee-bps` and `--execution-bps`;
change EMA periods and size with `--fast`, `--slow`, and `--size`.

Reports are in `reports/coinbase-2025-01-ema/`:

- `summary.json`: settings, dataset/code hashes, engine version and headline results.
- `fills.csv`, `orders.csv`, `positions.csv`, `account.csv`: Nautilus execution reports.
- `signals.csv`: completed-candle EMA values and targets.
- `equity.csv`: hourly closing equity, cash, BTC inventory and drawdown.

Equity includes actual reported commissions and marks any remaining BTC at the last
close; the runner does not force liquidation. Drawdown is measured at hourly closes,
not intrabar. An independent fill ledger is reconciled to the engine's final cash
(within one cent) and BTC inventory. Open positions have not paid a hypothetical
future exit fee. Dataset checksums are verified before replay.

The first January run processed 744 candles without gaps. With $10,000 initial cash,
it ended at $9,730.34: **-$269.66 (-2.6966%)**, including $144.00 in fees, across
24 fills / 12 round trips, with no remaining BTC. Maximum hourly-close drawdown was
3.1576%. This is one illustrative in-sample run, not evidence of a trading edge.
Current instrument increments are used; historical rule changes are not reconstructed.

Tests use small synthetic fixtures and mocked HTTP responses, so CI does not need
credentials, internet access to Coinbase, or the locally downloaded month.

## Layout

```text
src/trading_system/
  doctor.py                 Offline installation and adapter checks
  data/coinbase.py          Public historical downloader and catalog builder
  strategies/ema.py         Long-only EMA with next-quote execution
  runners/backtest.py       Deterministic synthetic engine smoke test
  runners/historical.py     Saved Coinbase dataset backtest and reports
tests/                      Adapter and repeatability checks
.github/workflows/ci.yml     Windows and Linux verification
reports/                    Generated results (ignored)
```

## Next steps

1. Evaluate the fixed strategy on a separate, untouched period and compare a benchmark.
2. Connect Coinbase spot and dYdX perpetual market data separately.
3. Add sandbox execution, recovery and risk controls before considering real orders.

Coinbase means **Advanced Trade**, not Coinbase International Exchange. dYdX means
the **v4 Chain perpetuals adapter**, with USD quotes and USDC settlement. Connectivity
and supported products must be checked against this pinned release before use.

No credentials are required for the current commands. Keep any future secrets outside
Git. Data, reports, local environments and cache files are ignored.

## Upstream references

- [Installation and v2 release-candidate notes](https://nautilustrader.io/docs/latest/getting_started/installation/)
- [Coinbase integration](https://nautilustrader.io/docs/latest/integrations/coinbase/)
- [Coinbase Exchange historical candles](https://docs.cdp.coinbase.com/api-reference/exchange-api/rest-api/products/get-product-candles)
- [dYdX integration](https://nautilustrader.io/docs/latest/integrations/dydx/)
- [NautilusTrader source and license](https://github.com/nautechsystems/nautilus_trader)

`latest` documentation can move ahead of the pinned release. Verify API changes before
upgrading the dependency and commit the updated lockfile together with code changes.

This folder is an independent local Git repository. A GitHub remote and initial commit
have not been created.
