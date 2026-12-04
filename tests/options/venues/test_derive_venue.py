import json
from datetime import datetime, timezone

import httpx
import pytest

from crypto_straddle.venues import COSTS, VENUES, costs_for, make_venue
from crypto_straddle.venues.derive import DeriveClient, DeriveError, DeriveFees, DeriveVenue
from crypto_straddle.venues.derive.parsing import expiry_label, parse_option, parse_ticker

# Shapes copied from real Derive v3 public responses.
TICKER = {
    "t": 1796046593858,
    "A": "5.51856",
    "a": "58",
    "B": "9.46446",
    "b": "45",
    "M": "41",
    "I": "59240",
    "option_pricing": {"d": "0.05736", "i": "0.63247", "bi": "0.64389", "ai": "0.68134"},
}
INSTRUMENT = {
    "instrument_type": "option",
    "instrument_name": "BTC-20261201-62000-C",
    "is_active": True,
    "base_currency": "BTC",
    "option_details": {
        "index": "BTC-USD",
        "expiry": 1796198400,
        "strike": "62000",
        "option_type": "C",
    },
}


def test_parse_ticker_reads_compact_keys_and_greeks():
    q = parse_ticker("BTC-20261201-62000-C", TICKER)
    assert (q.bid, q.ask, q.bid_size, q.ask_size, q.mark) == (45.0, 58.0, 9.46446, 5.51856, 41.0)
    assert q.ts == pytest.approx(1796046593.858)
    assert q.iv == pytest.approx(0.63247)
    assert q.delta == pytest.approx(0.05736)


def test_parse_option_and_rejects_non_options():
    opt = parse_option(INSTRUMENT)
    assert opt is not None
    assert (opt.underlying, opt.right, opt.strike, opt.expiry, opt.active) == (
        "BTC",
        "C",
        62000.0,
        1796198400,
        True,
    )
    assert parse_option({"instrument_name": "BTC-PERP", "option_details": None}) is None


def test_expiry_label_is_utc_date():
    eight_am_utc = int(
        datetime(2026, 12, 1, 8, tzinfo=timezone.utc).timestamp()
    )  # Derive's expiry time
    assert expiry_label(eight_am_utc) == "20261201"


def _venue(handler) -> DeriveVenue:
    client = DeriveClient(
        "https://example.test/v3/public",
        transport=httpx.MockTransport(handler),
        sleep=lambda s: None,
    )
    return DeriveVenue(client)


def test_client_retries_server_errors_then_succeeds():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if len(calls) < 3:
            return httpx.Response(521)
        return httpx.Response(200, json={"result": [{"currency": "BTC", "spot_price": "60000.5"}]})

    assert _venue(handler).spot("BTC") == 60000.5
    assert calls == ["/v3/public/get_all_currencies"] * 3


def test_client_gives_up_after_attempts_and_surfaces_api_errors():
    with pytest.raises(DeriveError, match="after 3 attempts"):
        _venue(lambda r: httpx.Response(503)).spot("BTC")
    with pytest.raises(DeriveError, match="bad params"):
        _venue(lambda r: httpx.Response(200, json={"error": {"message": "bad params"}})).spot("BTC")


def test_options_follow_pagination():
    def handler(request: httpx.Request) -> httpx.Response:
        page = json.loads(request.content)["page"]
        raw = dict(INSTRUMENT, instrument_name=f"BTC-20261201-{62000 + page}-C")
        raw["option_details"] = dict(INSTRUMENT["option_details"], strike=str(62000 + page))
        return httpx.Response(
            200, json={"result": {"instruments": [raw], "pagination": {"num_pages": 3}}}
        )

    names = [o.name for o in _venue(handler).options("BTC")]
    assert names == ["BTC-20261201-62001-C", "BTC-20261201-62002-C", "BTC-20261201-62003-C"]


def test_option_quotes_request_the_expiry_date():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(json.loads(request.content))
        return httpx.Response(200, json={"result": {"tickers": {"BTC-20261201-62000-C": TICKER}}})

    eight_am_utc = int(datetime(2026, 12, 1, 8, tzinfo=timezone.utc).timestamp())
    quotes = _venue(handler).option_quotes("BTC", eight_am_utc)
    assert seen["expiry_date"] == "20261201" and seen["currency"] == "BTC"
    assert quotes["BTC-20261201-62000-C"].ask == 58.0


def test_derive_fees_use_the_cheaper_of_spot_rate_and_price_cap():
    fees = DeriveFees()
    assert fees.leg_fee(1.0, price=500, spot=60_000) == pytest.approx(0.5 + 18.0)  # 0.03% of spot
    assert fees.leg_fee(2.0, price=40, spot=60_000) == pytest.approx(0.5 + 2 * 5.0)  # 12.5% of $40
    assert fees.leg_fee(0.0, price=40, spot=60_000) == 0.0


def test_registry():
    assert "derive" in VENUES and "derive" in COSTS
    assert isinstance(costs_for("derive"), DeriveFees)
    assert costs_for("somewhere-new").leg_fee(1, 100, 60_000) == pytest.approx(
        0.1
    )  # default 0.1% of premium
    with pytest.raises(ValueError, match="unknown venue"):
        make_venue("nope")
