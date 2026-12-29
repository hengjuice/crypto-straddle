# crypto-straddle

**Record, backtest and paper-trade crypto option strangles and straddles using only public market data.**

![Python](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)
![uv](https://img.shields.io/badge/managed%20with-uv-DE5FE9)
![Paper trading only](https://img.shields.io/badge/trading-paper%20only-2ea44f)

No account, wallet or real orders: it reads public order books and simulates fills.

---

## The idea

A **strangle** (OTM call + OTM put) or **straddle** (call + put at one strike) pays off when the
price makes a big move in either direction. Its price shows how big a move the market expects:
the **implied volatility**.

The built-in `vol-gap` strategy compares that with how much the price is **actually** moving:

| Realized vs implied vol | Options look... | Action |
|---|---|---|
| Realized ≫ implied | cheap | **Buy** the package |
| Implied ≫ realized | expensive | **Sell** the package |
| Close together | fairly priced | Stay **flat** |

## Quick start

```bash
uv sync                                                   # install (needs uv)
uv run straddle list                                      # what's available

uv run straddle record   --minutes 30                     # save live data
uv run straddle backtest --data data/                     # test a strategy on it
uv run straddle paper    --product straddle --minutes 60  # trade live, on paper
uv run straddle dashboard                                 # watch it in the browser
```

Each run writes `report.json`, `equity.parquet`, `fills.parquet` and `events.jsonl` to `runs/`.

## Dashboard

`straddle dashboard` opens a local web page (http://127.0.0.1:8050) that lists every run
in `runs/` and shows how it performed:

![Dashboard showing a finished paper run](docs/dashboard.jpg)

- **Runs list:** every paper run and backtest, with status (live, done, stopped) and PnL.
- **KPI tiles:** equity, net PnL, fees, trades, position and max drawdown.
- **Charts** with a shared crosshair: package bid/mid/ask with buy and sell fills, equity,
  position, implied vs realized volatility, and spot.
- **Tables:** current quotes for each leg, and the trade history.
- **Live and replay:** live paper runs update every second. Finished runs and backtests
  can be replayed at 1× to 300× speed, or scrubbed to any moment.

It reads the `events.jsonl` file each run writes as it goes, so you can open it before,
during or after a run. It binds to localhost only and needs no extra Python packages.

---

## Architecture

Each box is a folder in `src/crypto_straddle/`. Data flows left to right, and every
folder depends only on the ones before it, so each part can be swapped on its own.

```mermaid
flowchart LR
    subgraph IN["Market data"]
        V["venues<br/><i>exchange adapters</i>"]
        H[("recordings<br/><i>.jsonl files</i>")]
    end

    P["products<br/><i>which package</i>"]
    D["data<br/><i>live feed, history</i>"]
    E{{"engine<br/><i>event loop</i>"}}
    S["strategies<br/><i>long, short, flat</i>"]
    X["execution<br/><i>paper broker, fees</i>"]
    R[("results<br/><i>report, events, fills</i>")]
    UI["dashboard<br/><i>live and replay</i>"]

    V --> D
    H --> D
    P --> D
    D -- snapshots --> E
    E <-->|"snapshot / decision"| S
    E <-->|"order / fill"| X
    E --> R
    R --> UI
```

`core` (instruments, quotes, packages, snapshots) is the shared language between all of
them, and `apps` + `cli.py` wire them into the commands.

## Workflow

The same engine runs backtests and live paper trading. A paper run saves every snapshot it
sees, so you can replay it in a backtest later and get the identical result.

```mermaid
flowchart LR
    V["Venue<br/><i>live order book</i>"] --> F["Live feed<br/><i>product picks the package</i>"]
    F -- "record / paper" --> REC[("snapshots.jsonl")]
    F -- "paper: live" --> LOOP
    REC -- "backtest: replay" --> LOOP

    subgraph LOOP["Engine loop"]
        direction TB
        E1["Step 1: fill the last decision<br/>at this snapshot's prices"] --> E2["Step 2: value<br/>the position"] --> E3["Step 3: strategy<br/>decides"]
    end

    LOOP --> OUT[("report.json<br/>events.jsonl<br/>fills.parquet")]
    OUT --> UI["Dashboard"]
```

| Command | Data comes from | Runs the engine? |
|---|---|---|
| `straddle record` | live venue → saved to disk | no |
| `straddle paper` | live venue → saved to disk **and** traded | yes |
| `straddle backtest` | saved recordings, replayed in time order | yes |
| `straddle walk-forward` | saved recordings, split into training and test windows | yes, once per parameter set and window |
| `straddle dashboard` | the `runs/` folder | no, it only displays results |

A decision is always filled on the **next** snapshot, so a strategy can never trade on prices
it had no time to react to.

---

## Walk-forward evaluation

A backtest that tunes and scores a strategy on the same data flatters it. `walk-forward`
chooses parameters on one window and tests that choice on the next, then moves both forward
by one test window:

```
fold 1  [------ train ------][ test ]
fold 2          [------ train ------][ test ]
fold 3                  [------ train ------][ test ]
```

```bash
uv run straddle walk-forward --data data/derive/ \
  --train-hours 336 --test-hours 168 \
  --param entry=0.2,0.1,0.3 --param lookback_seconds=900,1800,3600
```

Every combination of the `--param` values is tried on each training window, and the one with
the best `--objective` (`pnl` after fees, or `sharpe`) is used on the test window. Ties keep
the earlier combination, so list the value you would use by default first. Without `--param`
the defaults are tested as they are.

| File | Contents |
|---|---|
| `report.json` | `out_of_sample` totals, then each fold's chosen parameters with its `in_sample` and `out_of_sample` results kept apart |
| `oos_equity.parquet`, `oos_fills.parquet` | test windows only |
| `in_sample_candidates.parquet` | training score of every combination; never a performance result |

How the windows are run:

- **No test data reaches the choice.** At the start of a window, signals are warmed up with
  earlier spot prices only.
- **Every window starts flat, with the same capital, and ends flat.** Profits add up rather than
  compound, and closing at each window end costs a little more than trading straight through.
- **Incomplete test windows are dropped** (`unused_seconds`), and folds with fewer than two
  snapshots in a window are listed in `skipped_folds`. `max_gap_seconds` shows holes in the rest.
- **`folds_without_training_trades`** lists folds where no combination traded in training. The
  choice there means nothing.

Annualized Sharpe is meaningless on windows of minutes or hours. Trying more combinations,
or rerunning after looking at the out-of-sample result, makes that result optimistic again.

### How long a recording is needed

The sample in `tests/options/fixtures/` is 132 snapshots over 3 minutes. It only checks that the
code runs. Results from it, good or bad, say nothing about the strategy.

What counts is days, not snapshots. The products pick the nearest expiry at least 6 hours away,
and `vol-gap` stays out within 12 hours of expiry. With daily expiries at 08:00 UTC, that is one
cycle a day with no trading from about 20:00 to 02:00 UTC, so use windows of whole days.

| Goal | Recording | Why |
|---|---|---|
| Check the pipeline on real data | 3 days (`--train-hours 48 --test-hours 24`) | One fold |
| First look at costs and stability | 5 weeks (`336` / `168`) | Three one-week tests; enough to see fees outweigh the signal, not to show an edge |
| Evidence of an edge | A year or more of test windows | See below |

A Sharpe ratio measured over `T` years has a standard error of roughly `1 / sqrt(T)`. A strategy
whose true Sharpe is 2 therefore needs about 1 year of out-of-sample results to stand two standard
errors above zero, and one whose true Sharpe is 1 needs about 4 years. Vendor history, converted
as described in `data/historical.py`, is the practical way to get there sooner.

### How to collect it

```bash
mkdir -p data/derive
while true; do
  uv run straddle record --venue derive --product strangle --interval 5 \
    --minutes 50400 --out "data/derive/btc_strangle_$(date -u +%Y%m%dT%H%M%SZ).jsonl"
  sleep 30
done
```

- **Use a machine that stays on.** The recorder exits after 5 failed polls in a row; the loop
  starts it again in a new file. Pass the folder to `--data` and the files are merged in time order.
- **Keep one venue, underlying and product per folder.** Mixing them is rejected.
- **Record every 5 seconds, and do not change it midway.** Realized volatility and the delay
  before a fill both depend on the interval, so results from different intervals are not comparable.
  `vol-gap` needs 30 points in its 15-minute lookback, so it never trades if polls are over 31
  seconds apart.
- **Expect about 14 MB a day** at 5 seconds with two legs, so 0.5 GB for 5 weeks and 5 GB for a year.
- **Expect about 3 seconds of computing per recorded day, per combination.** Nine combinations over
  5 weeks take roughly 20 minutes. One fold is held in memory, about 0.6 GB for 3 weeks of data.
- **Check the recording version before starting a long run.** Version 2 (`"v": 2` on each line)
  stores quotes only for the package selected at that moment. When the strike changes, a held
  position has no more quotes, so it is closed at its last ones, and no later code change can
  recover the missing prices. If strike handling is about to change, start recording after it does.

---

## Project layout

```
src/crypto_straddle/
├── core/          shared types: Option, Quote, Package, Snapshot
├── venues/        exchange adapters
│   ├── interface.py     what a venue must provide
│   └── derive/          Derive: HTTP client, parsing, fees
├── products/      which package to trade
│   ├── interface.py     what a product must provide
│   └── library/         strangle.py · straddle.py
├── strategies/    whether to be long, short or flat
│   ├── interface.py     what a strategy must provide
│   ├── signals/         building blocks, e.g. realized volatility
│   └── library/         vol_gap.py · flat.py
├── data/          live feed, recordings, historical sources
├── execution/     paper broker and fee models
├── engine/        event loop, event log, results, metrics
├── apps/          record · backtest · walk-forward · paper workflows
├── dashboard/     local web UI: server, run store, static page
└── cli.py
```

The pluggable folders share one pattern: **`interface.py`** defines the contract,
**`library/`** (or one folder per venue) holds the implementations, and **`__init__.py`**
registers them by name for the CLI.

## Extending

| To add... | Create | Then register in |
|---|---|---|
| A venue (e.g. Deribit) | `venues/deribit/` implementing `spot`, `options`, `option_quotes`, `costs` | `venues/__init__.py` (`VENUES`, `COSTS`) |
| A package shape (e.g. call spread) | `products/library/call_spread.py` returning legs with ratios (negative = sold) | `products/__init__.py` |
| A strategy | `strategies/library/my_strategy.py` with `decide(snapshot, context)` | `strategies/__init__.py` |
| A reusable signal | `strategies/signals/my_signal.py` | (import it from your strategy) |
| A historical data source | a class in `data/historical.py` that yields `Snapshot`s in time order | (pass it to `apps.backtest`) |

Pricing, sizing, fees, recording, backtesting and paper trading then work with it automatically.

---

## Simulation rules

- **Fills:** buys pay the ask, sells receive the bid, leg by leg. Positions are valued at their exit price.
- **Fees:** each venue sets its own. Derive charges per leg `$0.50 + contracts × min(0.03% × spot, 12.5% × price)`.
- **Size:** each fill is capped at the visible size of the thinnest leg. The final close is never capped.
- **Rebalancing:** same-side resizes under 20% are skipped, to save costs.
- **Strike changes:** if the product switches to a new package, the old one is closed at its last quotes.

## Limitations

- Paper trading at displayed top of book only. No queue position or market impact.
- Positions are not delta-hedged, so results include price direction as well as volatility.
- On Derive, fees and spreads currently outweigh short-horizon edges. Check `runs/` before drawing conclusions.

## Roadmap

- [ ] Delta-hedge with the perpetual
- [ ] Deribit adapter
- [x] Walk-forward evaluation (the tool; it still needs a long recording)
- [ ] Better volatility forecasts (EWMA, HAR)

## Development

```bash
uv run pytest -q          # tests mirror the src/ layout
```

Set `DERIVE_API_URL` to point at a different Derive API host.
