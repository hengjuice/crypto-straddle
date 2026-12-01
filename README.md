# crypto-straddle

Record, backtest and paper-trade BTC option strangles on [Derive](https://derive.xyz) using only
public market data. No account, wallet or real orders.

## The idea

A strangle (an out-of-the-money call plus an out-of-the-money put) pays off when BTC makes a big
move in either direction. Its price tells you how much movement the market expects, expressed as
**implied volatility**. This project compares that with how much BTC is **actually** moving
(realized volatility):

- realized well above implied → options look cheap → **buy** the strangle
- implied well above realized → options look expensive → **sell** the strangle
- otherwise → stay flat

Implied vol comes straight from Derive's per-option IVs, so both numbers are annualized on the same
scale. Positions are held until the gap closes, not flipped on every wiggle, to keep spread costs down.

## How it works

```
Derive public API ──► LiveFeed ──► Snapshot stream ──► engine.run ──► report.json
 (instruments,        picks the      (saved to JSON     strategy decides,   equity.parquet
  spot, tickers)      strangle       lines as it goes)  paper broker fills  fills.parquet
```

| Module | Job |
|---|---|
| `derive.py` | Public API client with retries; parses instruments and tickers (incl. IV and delta) |
| `selection.py` | Nearest liquid OTM call above spot + OTM put below spot; walks outward past thin strikes, then to the next expiry |
| `feed.py` | Live snapshots, periodic instrument reloads, crash-safe recording, replay loading |
| `strategy.py` | `VolGap` (realized vs implied) and `StayFlat`; timestamp-aware realized vol |
| `broker.py` | Paper fills at real bids/asks, Derive-style fees, visible-size caps, rebalance band, roll handling |
| `engine.py` | Runs a strategy over a list or a live stream; decisions fill on the *next* snapshot |
| `metrics.py` | PnL, drawdown, Sharpe annualized from real elapsed time |

### Simulation rules worth knowing

- **Fills:** buys at both legs' asks, sells at the bids. Positions are valued at the price you could exit at.
- **Fees:** per leg, `base fee + contracts × min(taker rate × spot, cap × option price)`, defaulting to the
  values Derive publishes ($0.50, 0.03%, 12.5%). Check the current schedule before trusting results.
- **Size:** fills are capped at the visible size of the thinner leg. The final close is never capped, so every run ends flat.
- **Rebalance band:** same-side resizes under 20% of the position are skipped.
- **Strike changes:** when BTC moves and a different strangle becomes the target, the old one is closed at its
  last known quotes rather than being revalued at the new strangle's prices.

## Usage

Requires [uv](https://docs.astral.sh/uv/).

```bash
uv sync

# record 30 minutes of live snapshots
uv run straddle record --minutes 30 --out data/btc.jsonl

# backtest a strategy on a recording
uv run straddle backtest --data data/btc.jsonl --strategy vol-gap

# paper-trade live for an hour (records as it goes; partial results are saved if the feed fails)
uv run straddle paper --minutes 60 --strategy vol-gap

uv run pytest -q
```

Outputs go to `runs/<mode>_<strategy>_<timestamp>/`. Set `DERIVE_API_URL` to point at a different API host.

## Limitations

- Paper trading only. Fills assume you can take the displayed top of book. There is no queue position,
  partial-fill latency or market impact beyond the size cap.
- Realized vol over minutes is noisy and is not the same horizon as an option expiring in days.
  Treat `VolGap` as a starting point, not a finished strategy.
- Positions are not delta-hedged, so results include BTC direction, not just volatility.

## Roadmap

- Delta-hedge with the BTC perpetual
- Longer recordings and walk-forward testing
- Better volatility forecasts (EWMA, HAR) matched to time-to-expiry
- More venues (Deribit for reference vol)
