"""Small constructors for test data."""

from __future__ import annotations

from pathlib import Path

from crypto_straddle.market import OptionInstrument, OptionQuote, Snapshot, Strangle

FIXTURES = Path(__file__).parent / "fixtures"
EXPIRY = 2_000_000_000  # far in the future


def quote(name: str, bid: float, ask: float, size: float = 5.0, *, bid_size: float | None = None, ask_size: float | None = None, iv: float | None = 0.6, delta: float | None = None) -> OptionQuote:
    return OptionQuote(
        name=name,
        bid=bid,
        ask=ask,
        bid_size=size if bid_size is None else bid_size,
        ask_size=size if ask_size is None else ask_size,
        mark=(bid + ask) / 2,
        ts=1.0,
        iv=iv,
        delta=delta,
    )


def strangle(call_strike: float = 61_000, put_strike: float = 59_000, *, call_bid: float = 500, call_ask: float = 520, put_bid: float = 480, put_ask: float = 500, size: float = 5.0, iv: float | None = 0.6, expiry: int = EXPIRY) -> Strangle:
    call = OptionInstrument(f"BTC-X-{int(call_strike)}-C", expiry, call_strike, "C")
    put = OptionInstrument(f"BTC-X-{int(put_strike)}-P", expiry, put_strike, "P")
    return Strangle(
        call,
        put,
        quote(call.name, call_bid, call_ask, size, iv=iv, delta=0.4),
        quote(put.name, put_bid, put_ask, size, iv=iv, delta=-0.4),
    )


def snapshot(ts: float, spot: float = 60_000, s: Strangle | None = None) -> Snapshot:
    return Snapshot(ts=ts, spot=spot, strangle=s or strangle())
