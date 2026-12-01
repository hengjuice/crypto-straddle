# crypto-straddle

Record, backtest and paper-trade option packages (strangles, straddles, ...) on crypto
venues using only public market data. No account, wallet or real orders.

## The idea

A strangle (OTM call + OTM put) or straddle (call + put at one strike) pays off when the
underlying makes a big move in either direction. Its price implies how much movement the
market expects (**implied volatility**). The built-in `vol-gap` strategy compares that with how
much the underlying is **actually** moving (realized volatility):

- realized well above implied → options look cheap → **buy** the package
- implied well above realized → options look expensive → **sell** the package
- otherwise → stay flat

## Project layout

```
src/crypto_straddle/
├── core/            Venue-agnostic types everything else speaks
│   ├── instruments.py   Option, Perpetual
│   ├── quotes.py        Quote (bid/ask/sizes, venue IV and delta)
│   ├── package.py       Leg + Package: any combination of legs and ratios
│   └── snapshot.py      Snapshot: one moment = venue, spot, package to trade
│
├── venues/          Exchange adapters                         ← add venues here
│   ├── base.py          Venue interface: spot, options, option_quotes, costs
│   ├── __init__.py      registry: VENUES, COSTS
│   └── derive/          client.py (HTTP), parsing.py, venue.py (+ DeriveFees)
│
├── products/        Which package to trade right now          ← add instruments here
│   ├── base.py          Product interface, MarketView, LiquidityRules
│   ├── strangle.py      nearest liquid OTM call + put
│   └── straddle.py      call + put at the liquid strike nearest spot
│
├── strategies/      Whether to be long, short or flat         ← add strategies here
│   ├── base.py          Strategy interface, Decision, Side, Context
│   ├── indicators.py    SpotHistory, realized vol
│   ├── vol_gap.py       realized vs implied vol
│   └── flat.py          never trades (baseline)
│
├── data/            Where snapshots come from
│   ├── live.py          LiveFeed (venue + product) and stream()  ← paper trading
│   ├── recording.py     JSON-lines writer/reader
│   └── historical.py    RecordingSource; plug in vendor data   ← backtesting
│
├── execution/       Simulated fills
│   ├── broker.py        PaperBroker: bid/ask fills, size caps, rebalance band, package switches
│   └── costs.py         CostModel interface, NoCosts, ProportionalCosts
│
├── engine/          The loop shared by backtest and paper trading
│   ├── loop.py          run(snapshots, strategy, config)
│   ├── results.py       RunResult → report.json, equity.parquet, fills.parquet
│   └── metrics.py       PnL, drawdown, Sharpe (real elapsed time)
│
├── apps/            Workflows: record.py, backtest.py, paper.py
└── cli.py           `straddle record | backtest | paper | list`
```

Dependencies flow one way: `core` ← `venues` / `products` / `strategies` ← `data` / `execution`
← `engine` ← `apps` ← `cli`. Strategies never talk to venues, and venues never know about
strategies, so each piece can be swapped on its own.

**Backtest and paper trading share one engine.** A paper run records every snapshot it sees,
so it can be replayed through the backtester and give the same result.

## Usage

Requires [uv](https://docs.astral.sh/uv/).

```bash
uv sync
uv run straddle list                                   # venues, products, strategies available

# record live data for later
uv run straddle record --venue derive --product strangle --minutes 30

# backtest on recordings: files and/or folders, optionally a time window (UTC)
uv run straddle backtest --data data/derive --strategy vol-gap --start 2026-12-01T00:00

# paper-trade live (records as it goes; partial results are saved if the feed fails)
uv run straddle paper --product straddle --strategy vol-gap --minutes 60

uv run pytest -q
```

Outputs go to `runs/<mode>_..._<timestamp>/`: `report.json`, `equity.parquet`, `fills.parquet`
and, for paper runs, `snapshots.jsonl`.

## Extending

### 1. A new venue (e.g. Deribit)

1. Create `venues/deribit/` with a class implementing `venues/base.py::Venue`:
   `spot()`, `options()`, `option_quotes()` and `costs()`, converting the venue's payloads into
   `core` types.
2. Register it in `venues/__init__.py`: add it to `VENUES`, and its fee model to `COSTS`.
3. Add tests with recorded payloads, like `tests/venues/test_derive_venue.py`.

Every product, strategy, the recorder, backtester and paper trader then work on it unchanged.

### 2. A new instrument or package

- **A new package shape** (call spread, butterfly, risk reversal): add a class in `products/`
  whose `select(market)` returns a `Package` of `Leg`s with ratios (negative for sold legs).
  Register it in `products/__init__.py`. Pricing, sizing, fees and recording already handle
  any legs and ratios.
- **A new contract type** (e.g. perpetuals for hedging): `core/instruments.py` already has
  `Perpetual`. Add a venue method to fetch its quotes and a product that includes it as a leg.

### 3. A new strategy

Add `strategies/my_strategy.py` with a class that has a `name` and
`decide(snapshot, context) -> Decision`, then register it in `strategies/__init__.py`.
`context.spot_history` gives timestamped spot prices. Put reusable signals in `indicators.py`.

### 4. Backtesting on other historical data

Anything that yields `Snapshot`s in time order can be backtested. `RecordingSource` reads this
project's recordings. For vendor data (Tardis, Databento, ...) write a source in
`data/historical.py` that converts their files into Snapshots, using a product to pick the
package at each moment.

### 5. Paper trading

`straddle paper` combines a venue + product (`LiveFeed`) with a strategy through the same
engine as the backtester. Change `BrokerConfig` (capital, rebalance band, size caps,
slippage) via the CLI flags or in code.

## Simulation rules

- **Fills:** buying a package pays each long leg's ask (and receives each short leg's bid),
  and selling does the reverse. Positions are valued at their exit price.
- **Fees:** per venue. Derive: per leg `$0.50 + contracts × min(0.03% × spot, 12.5% × option price)`.
  Check the venue's current schedule before trusting results.
- **Size:** fills are capped at the visible size of the thinnest leg. The final close is
  never capped, so every run ends flat.
- **Rebalance band:** same-side resizes under 20% of the position are skipped.
- **Package switches:** when the product picks a different package (e.g. spot moved past a
  strike), the old one is closed at its last known quotes, not revalued at the new one's prices.
- **Timing:** a decision made on one snapshot fills on the next one.

## Limitations

- Paper trading only, at displayed top of book. There is no queue position or market impact
  beyond the size cap.
- Realized vol over minutes is noisy and is a different horizon from an option expiring in
  days. Treat `vol-gap` as a starting point.
- Positions are not delta-hedged, so results include direction, not just volatility.
- Early results on Derive: fees and spreads dominate short-horizon trading. See `runs/` after
  a paper session.

## Roadmap

- Delta-hedge with the perpetual
- Deribit venue adapter (reference vol, deeper books)
- Walk-forward evaluation over longer recordings
- Better volatility forecasts (EWMA, HAR) matched to time to expiry
