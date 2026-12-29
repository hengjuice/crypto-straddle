import json
from dataclasses import replace

import httpx
import pytest
from builders import snapshot, strangle

from crypto_straddle.apps import backtest
from crypto_straddle.data import LiveFeed, RecordingSource, RecordingWriter
from crypto_straddle.products import Strangle
from crypto_straddle.strategies import VolGap
from crypto_straddle.venues import COSTS, VENUES, costs_for
from crypto_straddle.venues.deribit import DeribitClient, DeribitError, DeribitFees, DeribitVenue
from crypto_straddle.venues.deribit.client import TickerStream
from crypto_straddle.venues.deribit.venue import parse_option, parse_ticker
from trading_system.catalog import strategy_catalog
from trading_system.cli import main

NOW = 1_796_373_000.0
EXPIRY = int(NOW + 86400 * 7)


def instrument(right="call", strike=61000, **changes):
    return {
        "kind": "option",
        "instrument_name": f"BTC_USDC-11DEC26-{strike}-{right[0].upper()}",
        "base_currency": "BTC",
        "quote_currency": "USDC",
        "settlement_currency": "USDC",
        "price_index": "btc_usdc",
        "instrument_type": "linear",
        "state": "open",
        "is_active": True,
        "option_type": right,
        "strike": strike,
        "expiration_timestamp": EXPIRY * 1000,
        "contract_size": 1.0,
        "min_trade_amount": 0.01,
        **changes,
    }


def ticker(name, **changes):
    return {
        "instrument_name": name,
        "timestamp": NOW * 1000,
        "state": "open",
        "best_bid_price": 500,
        "best_ask_price": 510,
        "best_bid_amount": 0.25,
        "best_ask_amount": 0.5,
        "mark_price": 505,
        "mark_iv": 60.0,
        "greeks": {"delta": 0.4},
        **changes,
    }


def notification(name, **changes):
    return {
        "method": "subscription",
        "params": {
            "channel": f"ticker.{name}.100ms",
            "data": ticker(name, **changes),
        },
    }


class Socket:
    def __init__(self, messages):
        self.messages = list(messages)
        self.sent = []
        self.closed = False

    def send(self, value):
        self.sent.append(json.loads(value))

    def recv(self, timeout):
        if not self.messages:
            raise TimeoutError
        item = self.messages.pop(0)
        if isinstance(item, Exception):
            raise item
        return json.dumps(item)

    def close(self):
        self.closed = True


def stream(socket, clock=lambda: NOW):
    return TickerStream(connect_fn=lambda *a, **kw: socket, clock=clock)


def test_linear_prices_amount_units_iv_and_timestamp():
    raw = instrument()
    option = parse_option(raw, "BTC")
    assert option.expiry == EXPIRY and option.right == "C"
    quote = parse_ticker(option.name, ticker(option.name))
    assert quote.bid == 500  # No BTC/USD price conversion.
    assert quote.bid_size == 0.25  # Amounts are underlying units, not contract counts.
    assert quote.iv == 0.6 and quote.delta == 0.4 and quote.ts == NOW
    assert parse_ticker(option.name, ticker(option.name, mark_iv=None)).iv is None
    assert not parse_ticker(option.name, ticker(option.name, best_bid_price=None)).two_sided


@pytest.mark.parametrize(
    "change",
    [
        {"settlement_currency": "BTC"},
        {"quote_currency": "BTC"},
        {"instrument_type": "reversed"},
        {"state": "locked"},
        {"state": "halted"},
        {"is_active": False},
        {"kind": "future"},
        {"base_currency": "SOL"},
        {"price_index": "btc_usd"},
        {"strike": "nan"},
        {"option_type": "unknown"},
    ],
)
def test_excludes_incompatible_instruments(change):
    assert parse_option(instrument(**change), "BTC") is None


def test_rest_retry_and_correct_usdc_metadata_request():
    seen = []

    def handler(request):
        seen.append(request)
        if len(seen) == 1:
            return httpx.Response(429)
        return httpx.Response(200, json={"result": [instrument(), instrument(state="locked")]})

    client = DeribitClient(transport=httpx.MockTransport(handler), sleep=lambda _: None)
    venue = DeribitVenue(client)
    try:
        assert len(venue.options("BTC")) == 1
        assert len(seen) == 2
        assert seen[-1].url.params["currency"] == "USDC"
        assert seen[-1].url.params["expired"] == "false"
        with pytest.raises(DeribitError, match="BTC and ETH"):
            venue.options("SOL")
    finally:
        venue.close()


@pytest.mark.parametrize(
    "payload, message",
    [
        ({"error": {"code": 123, "message": "bad request"}}, "bad request"),
        ({}, "no result"),
        ([], "JSON object"),
    ],
)
def test_rest_rejects_bad_responses(payload, message):
    client = DeribitClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=payload))
    )
    try:
        with pytest.raises(DeribitError, match=message):
            client.call("get_instruments")
    finally:
        client.close()


def test_stream_subscribes_caches_and_evicts_stale_quotes():
    clock = [NOW]
    socket = Socket([{"result": ["ticker.call.100ms"], "id": 1}, notification("call")])
    ticks = stream(socket, clock=lambda: clock[0])
    assert "call" in ticks.quotes(["call"])
    assert socket.sent[0]["method"] == "public/subscribe"
    assert socket.sent[0]["params"]["channels"] == ["ticker.call.100ms"]
    assert "call" in ticks.quotes(["call"])
    assert len(socket.sent) == 1
    clock[0] += 16
    assert ticks.quotes(["call"]) == {}
    ticks.close()
    assert socket.closed


@pytest.mark.parametrize("timestamp", [(NOW - 16) * 1000, (NOW + 60) * 1000, None])
def test_stream_rejects_bad_exchange_times(timestamp):
    assert stream(Socket([notification("call", timestamp=timestamp)])).quotes(["call"]) == {}


def test_stream_reconnects_after_disconnect_without_reusing_cache():
    first = Socket([notification("call"), OSError("disconnected")])
    second = Socket([notification("call", best_bid_price=450)])
    sockets = iter([first, second])
    ticks = TickerStream(connect_fn=lambda *a, **kw: next(sockets), clock=lambda: NOW)
    assert ticks.quotes(["call"])["call"]["best_bid_price"] == 500
    with pytest.raises(DeribitError, match="disconnected"):
        ticks.quotes(["call"])
    assert first.closed
    assert ticks.quotes(["call"])["call"]["best_bid_price"] == 450
    ticks.close()


def test_stream_subscription_error_and_partial_chain():
    with pytest.raises(DeribitError, match="too_many_requests"):
        stream(Socket([{"error": {"message": "too_many_requests"}}])).quotes(["call"])
    assert set(stream(Socket([notification("call")])).quotes(["call", "put"])) == {"call"}


def test_mock_connector_to_live_feed_selects_real_quoted_package():
    rows = [instrument(), instrument("put", 59000)]
    calls = []

    def handler(request):
        calls.append(request.url.path)
        result = rows if request.url.path.endswith("get_instruments") else {"index_price": 60000}
        return httpx.Response(200, json={"result": result})

    socket = Socket([notification(row["instrument_name"]) for row in rows])
    venue = DeribitVenue(DeribitClient(transport=httpx.MockTransport(handler)), stream(socket))
    feed = LiveFeed(venue, Strangle(), clock=lambda: NOW)
    try:
        snap = feed.poll()
        assert snap.venue == "deribit"
        assert snap.spot == 60000 and snap.package.iv == 0.6
        assert snap.package.bid == 1000 and snap.package.ask == 1020
        assert len(calls) == 2  # No REST ticker requests per option.
    finally:
        feed.close()
    assert socket.closed


def test_deribit_fee_cap_and_registry():
    assert "deribit" in VENUES and "deribit" in COSTS
    assert "deribit" in strategy_catalog()["vol-gap"].venues
    assert isinstance(costs_for("deribit"), DeribitFees)
    fee = DeribitFees()
    assert fee.leg_fee(2, 500, 60000) == pytest.approx(36)
    assert fee.leg_fee(-2, 40, 60000) == pytest.approx(10)
    assert fee.leg_fee(0, 500, 60000) == 0


def test_vol_gap_on_deribit_recording_trades_and_replays_with_fees(tmp_path):
    source = tmp_path / "deribit.jsonl"
    with RecordingWriter(source) as writer:
        for i in range(40):
            snap = replace(snapshot(NOW + i, package=strangle(expiry=EXPIRY)), venue="deribit")
            writer.write(snap)
    output = tmp_path / "run"
    assert (
        main(
            [
                "backtest",
                "--strategy",
                "vol-gap",
                "--venue",
                "deribit",
                "--data",
                str(source),
                "--output",
                str(output),
            ]
        )
        == 0
    )
    report = json.loads((output / "report.json").read_text())
    assert report["venue"] == "deribit" and report["trades"] >= 2
    assert report["settlement_currency"] == "USDC"
    assert report["market"] == "linear_options"
    assert report["fees_paid"] > 0 and "DeribitFees" in report["config"]["costs"]
    replay = backtest(RecordingSource([source]), VolGap())
    assert replay.metrics["pnl"] == pytest.approx(report["metrics"]["pnl"])
    assert replay.positions[-1] == 0


def test_each_expiry_keeps_its_connection_until_it_drops_out_of_the_polls(monkeypatch):
    later = EXPIRY + 86400
    rows = [instrument(), instrument(strike=62000, expiration_timestamp=later * 1000)]
    names = {EXPIRY: rows[0]["instrument_name"], later: rows[1]["instrument_name"]}
    sockets = []

    def connect(*args, **kwargs):
        sockets.append(Socket([notification(name) for name in names.values()]))
        return sockets[-1]

    monkeypatch.setattr(
        "crypto_straddle.venues.deribit.venue.TickerStream",
        lambda: TickerStream(connect_fn=connect, clock=lambda: NOW, initial_timeout=0.05),
    )
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json={"result": rows}))
    venue = DeribitVenue(DeribitClient(transport=transport))
    for _ in range(3):
        for expiry, name in names.items():
            assert set(venue.option_quotes("BTC", expiry)) == {name}
    assert len(sockets) == 2 and not any(s.closed for s in sockets)
    venue.option_quotes("BTC", later)
    venue.option_quotes("BTC", later)
    assert [s.closed for s in sockets] == [True, False]
    venue.close()
    assert sockets[1].closed
