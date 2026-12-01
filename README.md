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
```

Each run writes `report.json`, `equity.parquet` and `fills.parquet` to `runs/`.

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
    R[("results<br/><i>report, equity, fills</i>")]

    V --> D
    H --> D
    P --> D
    D -- snapshots --> E
    E <-->|"snapshot / decision"| S
    E <-->|"order / fill"| X
    E --> R
```

`core` (instruments, quotes, packages, snapshots) is the shared language between all of
them, and `apps` + `cli.py` wire them into the three commands.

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

    LOOP --> OUT[("report.json<br/>equity.parquet<br/>fills.parquet")]
```

| Command | Data comes from | Runs the engine? |
|---|---|---|
| `straddle record` | live venue → saved to disk | no |
| `straddle paper` | live venue → saved to disk **and** traded | yes |
| `straddle backtest` | saved recordings, replayed in time order | yes |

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
├── engine/        event loop, results, metrics
├── apps/          record · backtest · paper workflows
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
- [ ] Walk-forward evaluation on longer recordings
- [ ] Better volatility forecasts (EWMA, HAR)

## Development

```bash
uv run pytest -q          # tests mirror the src/ layout
```

Set `DERIVE_API_URL` to point at a different Derive API host.
