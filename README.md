# Trading system

One Python project for running different crypto strategies on supported exchanges.
It combines the Coinbase/NautilusTrader research project and the crypto-straddle
options project, with one environment, dependency lockfile, strategy catalog and CLI.

This combined project now lives in the existing `crypto-straddle` repository, retaining
its Git history. The Python distribution is named `trading-system` and its shared
command is `trading`.

## What works today

| Strategy | Exchange | Instrument | Backtest | Live paper trading |
|---|---|---|---|---|
| `ema` | Coinbase | BTC-USD spot | Saved hourly candles | Not connected |
| `vol-gap` | Derive | BTC option straddle/strangle | Saved snapshots | Yes |
| `vol-gap` | Deribit | BTC/ETH linear USDC option packages | Saved snapshots | Yes |
| `flat` | Derive | Option package baseline | Saved snapshots | Yes |
| `flat` | Deribit | Linear USDC option package baseline | Saved snapshots | Yes |

The dYdX engine binding passes offline import checks but has no configured feed or
runnable strategy. Other exchanges need adapters and matching accounting.
A run currently selects one strategy and one exchange. Simultaneous cross-exchange
orders, shared portfolio risk and capital allocation are future work.

The two engines keep their own position and execution rules: NautilusTrader handles
spot EMA research; the options engine handles multi-leg packages and its paper broker.
Sharing a launcher does not make those accounting models interchangeable.

## Setup

Use Python 3.13 and run these commands from the repository root (`crypto-straddle/`):

```powershell
uv --cache-dir .uv-cache sync --locked
uv --cache-dir .uv-cache run --locked trading list
uv --cache-dir .uv-cache run --locked trading doctor
```

No environment activation is needed. Keep the exact pinned NautilusTrader version
when reproducing existing results. The doctor checks imports, not exchange access.

## Run strategies

Coinbase EMA, using the existing local dataset:

```powershell
uv --cache-dir .uv-cache run --locked trading backtest --strategy ema --venue coinbase --dataset data/coinbase/btc-usd-2025-01-1h --output reports/ema-january
```

If the dataset is missing, download it first:

```powershell
uv --cache-dir .uv-cache run --locked trading download --venue coinbase
```

Options backtest using the bundled small fixture (an offline pipeline check):

```powershell
uv --cache-dir .uv-cache run --locked trading backtest --strategy vol-gap --venue derive --data tests/options/fixtures/derive_btc_strangle_sample.jsonl --output runs/options-smoke
```

Record fresh Derive data and replay it with different strategies:

```powershell
uv --cache-dir .uv-cache run --locked trading record --venue derive --minutes 30 --out data/derive/session.jsonl
uv --cache-dir .uv-cache run --locked trading backtest --strategy vol-gap --venue derive --data data/derive/session.jsonl --output runs/vol-gap-session
uv --cache-dir .uv-cache run --locked trading backtest --strategy flat --venue derive --data data/derive/session.jsonl --output runs/flat-session
```

Paper-trade options using live public quotes:

```powershell
uv --cache-dir .uv-cache run --locked trading paper --strategy vol-gap --venue derive --product straddle --minutes 60
uv --cache-dir .uv-cache run --locked trading dashboard
```

The existing dashboard displays **options runs only**, including replay. EMA reports
remain CSV plus `summary.json` in `reports/`. Options results are `report.json`,
Parquet and `events.jsonl` in `runs/`. `--output` selects an output folder for both
backtest engines (`--out` remains an options alias). Use a different folder for each
run. EMA defaults to a timestamped folder; the options engine retains its timestamped
run naming.

### Deribit

Deribit uses public REST for instrument metadata and the USDC index, and persistent
WebSocket ticker subscriptions for live quotes. No account or API keys are required.
The connector supports **BTC and ETH linear USDC-settled options**, with prices,
capital, fees and PnL in **USDC**. It excludes inverse BTC/ETH-settled contracts rather
than treating them as dollar contracts. Amounts are underlying coin units, and venue
IV percentages are converted to annualized decimal values for `vol-gap`.

```powershell
uv --cache-dir .uv-cache sync --locked
uv --cache-dir .uv-cache run --locked trading paper --strategy vol-gap --venue deribit --underlying BTC --product straddle --minutes 60 --output runs/deribit-btc-paper
uv --cache-dir .uv-cache run --locked trading backtest --strategy vol-gap --venue deribit --data runs/deribit-btc-paper/snapshots.jsonl --output runs/deribit-btc-replay
```

For recording without a strategy:

```powershell
uv --cache-dir .uv-cache run --locked trading record --venue deribit --underlying BTC --product straddle --minutes 30 --out data/deribit/btc-session.jsonl
```

Change `--underlying BTC` to `--underlying ETH` for ETH options. `--product strangle`
selects OTM legs instead of an ATM straddle. The strategy needs at least 30 snapshots
to estimate realized volatility and may remain flat if filters or signal thresholds
are not met. Recording a small sample does not establish profitability.

The standard taker fee is modeled per leg as
`abs(base_units) * min(0.0003 * index, 0.125 * option_price)`.
There is no fixed order charge; VIP tiers and maker rebates are not modeled. Reports
label the settlement and quote currency as USDC; dashboard dollar signs are generic
display formatting, not a USDC-to-USD conversion.

Tickers older than 15 seconds, future-dated tickers and closed books are excluded.
Initial collection is bounded; missing or thin quotes can skip a snapshot or move
selection to another expiry. A failed socket is cleared and the next poll reconnects.
The CLI closes both HTTP and WebSocket connections on exit. Programmatic callers
should call `feed.close()` or `venue.close()` in a `finally` block.

To use testnet, set **both** `DERIBIT_API_URL` to
`https://test.deribit.com/api/v2/public` and `DERIBIT_WS_URL` to
`wss://test.deribit.com/ws/api/v2` before starting the command. Production public data
is the default. Testnet liquidity does not represent production liquidity.

#### Lot sizes, margin and liquidation

Deribit paper runs and backtests follow Deribit's published rules for linear USDC
options in a segregated standard margin account, its default margin model. The values
are fixed copies in `venues/deribit/rules.py`, checked on 2026-12-29.

| | BTC | ETH |
|---|---|---|
| Order size and step (coins) | 0.01 | 0.1 |
| Initial margin, short call | `max(0.15 - OTM/S, 0.10) * S + mark` | `max(0.20 - OTM/S, 0.13) * S + mark` |
| Initial margin, short put | `max((0.15 - OTM/S) * S, 0.10 * K) + mark` | `max((0.20 - OTM/S) * S, 0.13 * K) + mark` |
| Maintenance margin, short call | `0.075 * S + mark` | `0.10 * S + mark` |
| Maintenance margin, short put | `0.075 * min(S, K) + mark` | `0.10 * min(S, K) + mark` |

`S` is the index, `K` the strike and `OTM` how far the option is out of the money.

- **Lots:** orders round down to whole lots; a target below one lot is not traded.
- **Opening shorts:** a short can grow only while the cash balance covers initial margin
  after the trade. This replaces the simple premium-based collateral rule, and usually
  makes shorts much smaller for the same capital.
- **Liquidation:** at each snapshot, if maintenance margin exceeds the cash balance, the
  broker buys back the fewest lots that restore it, up to the visible size. It pays the
  taker fee plus `min(0.0019 * S, 0.25 * option_price)` per coin. Such fills have the
  reason `liquidation`, and `report.json` counts them under `broker`.
- **Longs:** premium is paid in full, so they need no margin and are never liquidated.

What remains approximate:

- The index stands in for the expiry's underlying mark price in the `OTM/S` term.
- Both legs are margined separately and added up, with no offset for a straddle or
  strangle. Portfolio margin and cross-collateral are not modeled.
- The minimum order size is also used as the size step.
- Liquidation closes both legs together at top of book, and is checked only once per
  snapshot, so moves between snapshots are missed. Deribit's own order of closing
  positions is not reproduced.
- A loss larger than the account leaves a negative balance; there is no insurance fund.
- Price ticks, margin for resting orders, expiry delivery and its fee, and queue position
  are not modeled. Rolling still uses last-known quotes, and the final close is uncapped.

These are paper simulations, with no exchange order API.

References: [instrument metadata](https://docs.deribit.com/api-reference/market-data/public-get_instruments),
[ticker subscriptions](https://docs.deribit.com/subscriptions/market-data/tickerinstrument_nameinterval),
[linear USDC option sizes and margin](https://support.deribit.com/hc/en-us/articles/31424932728093-Linear-USDC-Options),
[margin balance](https://support.deribit.com/hc/en-us/articles/25944811317149),
[liquidations](https://support.deribit.com/hc/en-us/articles/25944769313309-Liquidations),
and [standard and liquidation fees](https://support.deribit.com/hc/en-us/articles/25944746248989-Fees).

Engine-specific help and parameters remain available:

```powershell
uv --cache-dir .uv-cache run --locked trading backtest --strategy ema --venue coinbase --help
uv --cache-dir .uv-cache run --locked trading paper --strategy vol-gap --venue derive --help
```

Unsupported strategy/exchange/mode combinations fail before running. For options
backtests, `--venue` must match the recorded data. Each recording set must contain
one venue, underlying and product kind; mixing them is rejected.

## Folder structure

```text
crypto-straddle/
  pyproject.toml                 One dependency list and all commands
  uv.lock                        Reproducible environment
  src/
    trading_system/
      cli.py                     Shared launcher
      catalog.py                 Supported strategy/exchange/mode combinations
      strategies/ema.py          Spot EMA strategy
      data/coinbase.py           Historical candles and Nautilus catalog
      runners/                   Nautilus backtests and reports
      doctor.py                  Offline engine checks
    crypto_straddle/             Integrated options engine
      core/                      Instruments, quotes, packages and snapshots
      venues/                    Derive and Deribit connectors and fee models
      products/                  Straddle/strangle selection
      strategies/
        interface.py             Decision contract
        signals/                 Reusable volatility calculations
        library/                 Vol-gap, flat and future strategies
      data/                      Live feeds, recording and replay
      execution/                 Paper fills, sizing and fees
      engine/                    Event loop, accounting and metrics
      apps/                      Record, backtest and paper workflows
      dashboard/                 Options dashboard and static assets
  tests/
    test_cli.py                  Shared routing and engine integration
    test_historical.py           Coinbase research tests
    test_installation.py         Nautilus checks
    options/                     Complete imported options test suite
  docs/
    options.md                   Detailed options guide
    spot.md                      Detailed Coinbase simulation assumptions
  data/                          Local datasets, ignored by Git
  reports/                       Spot reports, ignored by Git
  runs/                          Options reports, ignored by Git
```

`crypto_straddle` remains a Python package name inside this project so its imports,
recordings and engine code continue to work. It no longer needs its own installation.
This repository is the canonical combined project; make future changes here. Existing
options recordings and runs remain in `data/` and `runs/`. Coinbase datasets from the
earlier local project can be used with
`--dataset ../trading-system/data/coinbase/btc-usd-2025-01-1h`, and its reports remain
in `../trading-system/reports/`. No local datasets or run results were moved or overwritten.

## Add a strategy

**Options:** add `src/crypto_straddle/strategies/library/my_strategy.py` implementing
`name` and `decide(snapshot, context)`. Register its factory in
`crypto_straddle/strategies/__init__.py`. The shared catalog automatically includes
registered options strategies. They can then run with `--strategy my-strategy` in
both backtest and paper modes. The interface currently targets a side and size for
one selected package; independent leg management needs an engine extension.

**Spot or futures:** add a Nautilus strategy under `trading_system/strategies/`,
a matching runner under `runners/`, a catalog entry in `catalog.py`, and its dispatch
in `cli.py`. The current EMA runner is Coinbase-specific; a catalog entry alone
does not port it to a different instrument or exchange.

## Add an exchange

For options, implement the venue interface under `crypto_straddle/venues/<exchange>/`
and register its connector and fees in `venues/__init__.py`. Validate quote currency,
contract multipliers, settlement and margin against the broker model before enabling
it in the registry. The catalog uses registered options venues automatically, so only
register combinations that the broker can model correctly.

For Nautilus strategies, configure the venue data/execution adapter and instrument
in a runner, then expose only supported combinations in the shared catalog. Importing
an adapter does not mean a live connection is configured.

Rust or Go connectors can be separate processes which publish normalized market data.
A Python adapter must consume that stream and map instrument units and timestamps to
the relevant engine. There is no Rust/Go connector or message bus in this merge.

## Verification

```powershell
uv --cache-dir .uv-cache run --locked pytest --basetemp .pytest-tmp/local
uv --cache-dir .uv-cache run --locked ruff check .
uv --cache-dir .uv-cache run --locked ruff format --check .
```

Tests cover both engines, next-snapshot/next-quote execution, fees, accounting,
recording replay, dashboard endpoints and shared CLI routing. Network market data
is mocked; dashboard tests start a temporary localhost server. The imported options
code keeps its existing long lines exempt from the line-length rule.

The older commands (`straddle`, `trading-historical`, `trading-download`,
`trading-backtest`, `trading-doctor`) still work in this environment.

See [the options guide](docs/options.md) and [the spot guide](docs/spot.md) for the
existing strategy logic and simulation assumptions. Recorded option packages are
not delta-hedged; candle backtests use modeled quotes rather than historical books.
