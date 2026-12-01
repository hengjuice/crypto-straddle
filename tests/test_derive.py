import json
from datetime import datetime, timezone

import httpx
import pytest

from crypto_straddle.derive import DeriveClient, DeriveError, expiry_label, parse_instrument, parse_ticker

# Shapes copied from real Derive v3 public responses.
TICKER = {
    "t": 1796046593858, "A": "5.51856", "a": "58", "B": "9.46446", "b": "45", "M": "41", "I": "59240",
    "option_pricing": {"d": "0.05736", "i": "0.63247", "bi": "0.64389", "ai": "0.68134"},
}
INSTRUMENT = {
    "instrument_type": "option", "instrument_name": "BTC-20261201-62000-C", "is_active": True,
    "option_details": {"index": "BTC-USD", "expiry": 1796198400, "strike": "62000", "option_type": "C"},
}


def test_parse_ticker_reads_compact_keys_and_greeks():
    q = parse_ticker("BTC-20261201-62000-C", TICKER)
    assert (q.bid, q.ask, q.bid_size, q.ask_size, q.mark) == (45.0, 58.0, 9.46446, 5.51856, 41.0)
    assert q.ts == pytest.approx(1796046593.858)
    assert q.iv == pytest.approx(0.63247)
    assert q.delta == pytest.approx(0.05736)


def test_parse_instrument_and_rejects_non_options():
    inst = parse_instrument(INSTRUMENT)
    assert inst is not None and (inst.kind, inst.strike, inst.expiry, inst.active) == ("C", 62000.0, 1796198400, True)
    assert parse_instrument({"instrument_name": "BTC-PERP", "option_details": None}) is None


def test_expiry_label_is_utc_date():
    eight_am_utc = int(datetime(2026, 12, 1, 8, tzinfo=timezone.utc).timestamp())  # Derive's expiry time
    assert expiry_label(eight_am_utc) == "20261201"
    assert expiry_label(eight_am_utc + 16 * 3600 - 1) == "20261201"


def _client(handler) -> DeriveClient:
    return DeriveClient("https://example.test/v3/public", transport=httpx.MockTransport(handler), sleep=lambda s: None)


def test_client_retries_server_errors_then_succeeds():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if len(calls) < 3:
            return httpx.Response(521)
        return httpx.Response(200, json={"result": [{"currency": "BTC", "spot_price": "60000.5"}]})

    assert _client(handler).spot() == 60000.5
    assert calls == ["/v3/public/get_all_currencies"] * 3


def test_client_gives_up_after_attempts_and_surfaces_api_errors():
    with pytest.raises(DeriveError, match="after 3 attempts"):
        _client(lambda r: httpx.Response(503)).spot()
    with pytest.raises(DeriveError, match="bad params"):
        _client(lambda r: httpx.Response(200, json={"error": {"message": "bad params"}})).spot()


def test_instruments_follow_pagination():
    def handler(request: httpx.Request) -> httpx.Response:
        page = json.loads(request.content)["page"]
        raw = dict(INSTRUMENT, instrument_name=f"BTC-20261201-{62000 + page}-C")
        raw["option_details"] = dict(INSTRUMENT["option_details"], strike=str(62000 + page))
        return httpx.Response(200, json={"result": {"instruments": [raw], "pagination": {"num_pages": 3}}})

    names = [i.name for i in _client(handler).option_instruments()]
    assert names == ["BTC-20261201-62001-C", "BTC-20261201-62002-C", "BTC-20261201-62003-C"]
