import json
from dataclasses import replace

import httpx
import pandas as pd
import pytest
from builders import SAMPLE, Clock, FakeVenue, quote, snapshot, strangle

import crypto_straddle.data.live as live
from crypto_straddle.apps import backtest, paper_trade
from crypto_straddle.cli import main
from crypto_straddle.core import Package, PerpQuote, Snapshot
from crypto_straddle.data import LiveFeed, RecordingSource
from crypto_straddle.engine import EVENTS_FILE, run
from crypto_straddle.execution import BrokerConfig, HedgeConfig, PerpFees
from crypto_straddle.products import Strangle
from crypto_straddle.strategies import Decision, Side
from crypto_straddle.venues import perp_costs_for
from crypto_straddle.venues.deribit import DeribitClient, DeribitVenue
from crypto_straddle.venues.derive import DeriveClient, DeriveVenue


class Scripted:
    name = "scripted"

    def __init__(self, sides):
        self.sides = list(sides)

    def decide(self, snap, context):
        side = self.sides.pop(0) if self.sides else Side.FLAT
        return Decision(side, 0.102) if side is not Side.FLAT else Decision.flat()


def package(call_delta, put_delta=-0.4, **kwargs) -> Package:
    base = strangle(**kwargs)
    legs = tuple(
        replace(leg, quote=replace(leg.quote, delta=d))
        for leg, d in zip(base.legs, (call_delta, put_delta))
    )
    return replace(base, legs=legs)


def perp(bid=59_990.0, ask=60_010.0, size=5.0, rate=0.0) -> PerpQuote:
    return PerpQuote(quote("BTC-PERP", bid, ask, size, iv=None), rate)


def snap(ts, call_delta=0.7, perp_quote=None, **kwargs) -> Snapshot:
    return replace(snapshot(ts, package=package(call_delta, **kwargs)), perp=perp_quote or perp())


LONG = Side.LONG
# 0.102 of 10,000 at an ask of 1,020 is exactly one contract; delta 0.7 - 0.4 = +0.3.
FREE = HedgeConfig()


def test_hedge_fills_one_snapshot_after_the_options_and_ends_flat():
    result = run([snap(float(t)) for t in range(4)], Scripted([LONG] * 4), hedge=FREE)
    assert result.positions[:3] == pytest.approx([0, 1, 1])
    assert result.hedge_positions == pytest.approx([0, 0, -0.3, 0])
    assert [f.reason for f in result.hedge_fills] == ["rebalance", "close"]
    assert result.hedge_fills[0].price == 59_990  # sold at the bid
    assert result.hedge_fills[1].price == 60_010  # bought back at the ask
    assert result.hedge["pnl"] == pytest.approx(-0.3 * 20)
    assert result.hedge["spread_cost_in_price_pnl"] == pytest.approx(0.3 * 20)


def test_short_options_are_hedged_the_other_way():
    result = run([snap(float(t)) for t in range(4)], Scripted([Side.SHORT] * 4), hedge=FREE)
    assert result.positions[2] < 0
    assert result.hedge_positions[2] == pytest.approx(-0.3 * result.positions[2])


def test_band_ignores_small_delta_and_rehedges_to_neutral_outside_it():
    deltas = [0.45, 0.45, 0.45, 0.7, 0.7, 0.75, 0.75, 0.75]  # net: 0.05, 0.30, then 0.35
    snaps = [snap(float(i), d) for i, d in enumerate(deltas)]
    result = run(snaps, Scripted([LONG] * 8), hedge=FREE)
    assert result.hedge_positions == pytest.approx([0, 0, 0, 0, -0.3, -0.3, -0.3, 0])


def test_hedge_closes_after_the_options_are_closed():
    sides = [LONG, LONG, LONG, Side.FLAT, Side.FLAT, Side.FLAT]
    result = run([snap(float(t)) for t in range(6)], Scripted(sides), hedge=FREE)
    assert result.positions[3:] == pytest.approx([1, 0, 0])
    assert result.hedge_positions[3:] == pytest.approx([-0.3, -0.3, 0])
    assert result.hedge_fills[-1].reason == "rebalance"


def test_hedge_offsets_a_price_move():
    """Spot +1,000 with options repriced by exactly their delta: the hedge cancels the gain."""
    moved = dict(call_bid=1200, call_ask=1220, put_bid=80, put_ask=100)  # +700, -400
    before = [snap(float(t), perp_quote=perp(60_000, 60_000)) for t in range(3)]
    after = [snap(float(t), perp_quote=perp(61_000, 61_000), **moved) for t in (3, 4)]
    result = run(before + after, Scripted([LONG] * 5), hedge=FREE)
    assert result.hedge["option_pnl"] == pytest.approx(300 - 40)  # move less option spread
    assert result.hedge["pnl"] == pytest.approx(-300)


@pytest.mark.parametrize("call_delta, sign", [(0.7, +1), (0.1, -1)])
def test_positive_funding_pays_short_hedges_and_charges_long_ones(call_delta, sign):
    quotes = perp(60_000, 60_000, rate=0.0001)
    snaps = [snap(t * 3600.0, call_delta, quotes) for t in range(5)]
    result = run(snaps, Scripted([LONG] * 5), hedge=FREE)
    # 0.3 coins held for two hours at 0.01% per hour of 60,000
    assert result.hedge["funding"] == pytest.approx(sign * 0.3 * 60_000 * 0.0001 * 2)
    assert result.hedge["price_pnl"] == pytest.approx(0)


def test_missing_funding_rate_is_counted_not_guessed():
    quotes = PerpQuote(perp().quote, None)
    result = run(
        [snap(t * 3600.0, perp_quote=quotes) for t in range(5)], Scripted([LONG] * 5), hedge=FREE
    )
    assert result.hedge["funding"] == 0
    assert result.hedge["hours_without_funding_rate"] == pytest.approx(2)


def test_ledgers_add_up_and_option_trades_match_the_unhedged_run():
    snaps = [
        snap(float(t), 0.7 + 0.02 * t, call_bid=500 + 9 * t, call_ask=520 + 9 * t) for t in range(9)
    ]
    sides = [LONG] * 4 + [Side.SHORT] * 3 + [Side.FLAT] * 2
    config = BrokerConfig(rebalance_band=0.0)
    costs = PerpFees(taker_rate=0.0003, base_fee=0.1)
    plain = run(snaps, Scripted(sides), config)
    hedged = run(snaps, Scripted(sides), config, hedge=HedgeConfig(costs=costs, band=0.01))
    h = hedged.hedge
    assert hedged.fills == plain.fills and hedged.fees_paid == plain.fees_paid
    assert h["option_pnl"] == pytest.approx(plain.metrics["pnl"])
    assert h["pnl"] == pytest.approx(h["price_pnl"] + h["funding"] - h["fees_paid"])
    assert hedged.metrics["pnl"] == pytest.approx(h["option_pnl"] + h["pnl"])
    fills = hedged.hedge_fills
    assert h["fees_paid"] == pytest.approx(
        sum(0.1 + abs(f.units) * f.price * 0.0003 for f in fills)
    )
    assert h["pnl"] == pytest.approx(-sum(f.units * f.price + f.fees for f in fills))
    assert "hedge" not in plain.report() and plain.hedge_fills == []


def test_hedge_is_capped_at_visible_size_but_the_final_close_is_not():
    snaps = [snap(float(t), perp_quote=perp(size=0.15)) for t in range(5)]
    result = run(snaps, Scripted([LONG] * 5), hedge=FREE)
    assert result.hedge_positions == pytest.approx([0, 0, -0.15, -0.3, 0])
    assert result.hedge["capped_by_size"] == 1
    assert result.hedge_fills[-1].units == pytest.approx(0.3)


def test_missing_quotes_or_delta_keep_the_current_hedge():
    snaps = [snap(float(t)) for t in range(6)]
    snaps[3] = replace(snaps[3], perp=None)
    snaps[4] = snap(4.0, None)
    result = run(snaps, Scripted([LONG] * 6), hedge=FREE)
    assert result.hedge_positions == pytest.approx([0, 0, -0.3, -0.3, -0.3, 0])
    assert result.hedge["missing_quotes"] == 1 and result.hedge["missing_delta"] == 1


def test_band_must_be_valid():
    for band in (-0.1, float("nan")):
        with pytest.raises(ValueError):
            HedgeConfig(band=band)


# --- data and apps ------------------------------------------------------------


def test_snapshot_record_round_trips_and_old_records_still_load():
    s = snap(1.0, perp_quote=perp(rate=0.00001))
    assert Snapshot.from_record(json.loads(json.dumps(s.to_record()))) == s
    plain = snapshot(1.0)
    assert "perp" not in plain.to_record()
    assert Snapshot.from_record(plain.to_record()).perp is None


class PerpVenue(FakeVenue):
    perp_down = False

    def perpetual(self, underlying):
        if self.perp_down:
            raise RuntimeError("perp down")
        return perp(rate=0.00001)


def test_feed_only_requests_the_perpetual_when_asked_and_survives_its_failure():
    venue = PerpVenue()
    assert LiveFeed(venue, Strangle(), clock=Clock()).poll().perp is None
    feed = LiveFeed(venue, Strangle(), clock=Clock(), include_perpetual=True)
    assert feed.poll().perp == perp(rate=0.00001)
    venue.perp_down = True
    survived = feed.poll()
    assert survived is not None and survived.perp is None
    with pytest.raises(ValueError, match="perpetual"):
        LiveFeed(FakeVenue(), Strangle(), include_perpetual=True)


def test_hedged_paper_run_replays_identically(tmp_path, monkeypatch):
    class Directional(PerpVenue):
        def option_quotes(self, underlying, expiry):
            quotes = super().option_quotes(underlying, expiry)
            return {k: replace(q, delta=0.7 if k[-1] == "C" else -0.4) for k, q in quotes.items()}

    monkeypatch.setattr(live.time, "sleep", lambda s: None)
    ticks = iter(range(10_000))
    monkeypatch.setattr(live.time, "monotonic", lambda: next(ticks) * 0.5)
    clock = Clock()

    def advancing_clock():
        clock.now += 0.5
        return clock.now

    with pytest.raises(ValueError, match="include_perpetual"):
        paper_trade(
            LiveFeed(Directional(), Strangle()),
            Scripted([]),
            minutes=0.1,
            out_dir=tmp_path / "no",
            hedge=FREE,
        )
    feed = LiveFeed(Directional(), Strangle(), clock=advancing_clock, include_perpetual=True)
    result, _ = paper_trade(feed, Scripted([LONG] * 100), minutes=0.1, out_dir=tmp_path, hedge=FREE)
    assert result.hedge["trades"] >= 2 and result.hedge["fees_paid"] > 0
    replay = backtest(
        RecordingSource([tmp_path / "snapshots.jsonl"]),
        Scripted([LONG] * 100),
        BrokerConfig(costs=result.config.costs),
        hedge=FREE,
    )
    assert replay.equity == pytest.approx(result.equity)
    assert replay.hedge == pytest.approx(result.hedge)
    report = json.loads((tmp_path / "report.json").read_text())
    assert report["hedge"]["price_source"] == "perpetual"


def test_backtest_cli_hedges_old_recordings_at_spot_and_says_so(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr("crypto_straddle.cli.make_strategy", lambda name: Scripted([LONG] * 500))
    out = tmp_path / "bt"
    args = ["backtest", "--data", str(SAMPLE), "--out", str(out)]
    assert main([*args, "--delta-hedge", "--hedge-band", "0.01"]) == 0
    printed = capsys.readouterr().out
    assert "hedge trades" in printed and "no perpetual quotes" in printed
    report = json.loads((out / "report.json").read_text())
    h = report["hedge"]
    assert h["price_source"] == "spot_proxy" and h["funding"] == 0 and h["trades"] >= 2
    assert "base_fee=0.01" in h["costs"]  # Derive's perpetual fees
    assert report["metrics"]["pnl"] == pytest.approx(h["option_pnl"] + h["pnl"])
    assert len(pd.read_parquet(out / "hedge_fills.parquet")) == h["trades"]
    equity = pd.read_parquet(out / "equity.parquet")
    assert equity["hedge_pnl"].iloc[-1] == pytest.approx(h["pnl"])
    events = [json.loads(line) for line in (out / EVENTS_FILE).read_text().splitlines()]
    assert events[0]["delta_hedge"] is True
    assert sum(e["type"] == "hedge_fill" for e in events) == h["trades"]
    assert events[-1]["hedge"]["pnl"] == pytest.approx(h["pnl"])


def test_backtest_cli_is_unhedged_by_default(tmp_path):
    out = tmp_path / "bt"
    args = ["backtest", "--data", str(SAMPLE), "--out", str(out)]
    assert main(args) == 0
    assert "hedge" not in json.loads((out / "report.json").read_text())
    assert not (out / "hedge_fills.parquet").exists()
    with pytest.raises(ValueError, match="--delta-hedge"):
        main([*args, "--hedge-band", "0.1"])


# --- venues -------------------------------------------------------------------


def test_derive_perpetual_reads_the_perp_ticker_and_hourly_funding():
    seen = {}

    def handler(request):
        seen.update(json.loads(request.content))
        raw = {"t": 1000, "b": "59990", "a": "60010", "B": "2", "A": "3", "M": "60001"}
        return httpx.Response(
            200, json={"result": {"tickers": {"BTC-PERP": {**raw, "f": "0.00001"}}}}
        )

    venue = DeriveVenue(DeriveClient("https://x.test", transport=httpx.MockTransport(handler)))
    got = venue.perpetual("BTC")
    assert seen == {"currency": "BTC", "instrument_type": "perp"}
    assert (got.quote.bid, got.quote.ask, got.quote.ask_size) == (59990, 60010, 3)
    assert got.funding_rate == pytest.approx(0.00001)
    assert venue.perpetual("ETH") is None


def test_deribit_perpetual_converts_eight_hour_funding_to_hourly():
    class Tickers:
        closed = False
        state = "open"

        def quotes(self, names):
            assert names == ["BTC_USDC-PERPETUAL"]
            return {
                names[0]: {
                    "state": self.state,
                    "timestamp": 1000,
                    "best_bid_price": 59990,
                    "best_ask_price": 60010,
                    "best_bid_amount": 2,
                    "best_ask_amount": 3,
                    "mark_price": 60001,
                    "current_funding": 0.0008,
                    "funding_8h": 0.5,
                }
            }

        def close(self):
            self.closed = True

    tickers = Tickers()
    venue = DeribitVenue(DeribitClient(), perp_tickers=tickers)
    got = venue.perpetual("BTC")
    assert got.funding_rate == pytest.approx(0.0001)
    assert got.quote.two_sided and got.quote.bid_size == 2
    tickers.state = "closed"
    assert venue.perpetual("BTC") is None
    venue.close()
    assert tickers.closed


def test_perpetual_fees():
    assert perp_costs_for("derive").leg_fee(0.5, 60_000, 60_000) == pytest.approx(0.01 + 9)
    assert perp_costs_for("deribit").leg_fee(-0.5, 60_000, 60_000) == pytest.approx(10.5)
    assert perp_costs_for("new").leg_fee(1, 60_000, 60_000) == pytest.approx(30)
    assert perp_costs_for("derive").leg_fee(0, 60_000, 60_000) == 0
