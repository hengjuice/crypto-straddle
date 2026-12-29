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
| `straddle dashboard` | the `runs/` folder | no, it only displays results |

A decision is always filled on the **next** snapshot, so a strategy can never trade on prices
it had no time to react to.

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
├── apps/          record · backtest · paper workflows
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
- **Strikes:** an open position keeps its original strikes and expiry. The product's current
  selection is used only to open a position from flat, or on the other side after a reversal.
  While a position is open, strategies see the held package, so `vol-gap` applies its volatility,
  spread and time-to-expiry limits to that package rather than to the nearest strike.
- **Missing quotes:** if the held package is not quoted for a moment, it keeps its last known value
  and is not traded. `broker.unquoted` in `report.json` counts the steps that could not trade.
- **Expiry:** a position still open at expiry settles at intrinsic value, using the spot price seen
  closest to expiry, with no delivery fee. Its fill has the reason `expiry`.

### Recordings

Each snapshot holds the selected package plus quotes for every option selected earlier in the
same recording, until it expires. That covers any position a backtest of that recording can hold.

- **Older recordings (`"v": 2`)** still load, but hold only the selected package. When the selection
  changes in one of them, the open position is closed at its last quotes, as before. These closes
  have the reason `roll` and are counted in `broker.rolls`. Record new data to avoid them.
- **Several recordings in one backtest:** a new file does not know what was selected in the previous
  one, so a position carried into it may have no quotes until its strikes are selected again.

## Limitations

- Paper trading at displayed top of book only. No queue position or market impact.
- A position kept through a large move drifts away from the money, so its delta grows and its volatility exposure shrinks.
- Positions are not delta-hedged, so results include price direction as well as volatility.
- On Derive, fees and spreads currently outweigh short-horizon edges. Check `runs/` before drawing conclusions.

## Roadmap

- [ ] Delta-hedge with the perpetual
- [ ] Deribit adapter
- [ ] Walk-forward evaluation on longer recordings
- [ ] Better volatility forecasts (EWMA, HAR)

## Development

```bash
uv run pytest -q          # tests mirror the src/ layout
```

Set `DERIVE_API_URL` to point at a different Derive API host.
