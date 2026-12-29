"""Linear USDC options only; prices and amounts stay in USDC/base-coin units."""

from __future__ import annotations

import math
from dataclasses import dataclass

from crypto_straddle.core import Option, Quote
from crypto_straddle.core.quotes import optional_float
from crypto_straddle.venues.deribit.client import DeribitClient, DeribitError, TickerStream


def number(value) -> float:
    result = optional_float(value)
    return result if result is not None else 0.0


def parse_option(raw: dict, underlying: str) -> Option | None:
    if (
        raw.get("kind") != "option"
        or raw.get("base_currency") != underlying
        or raw.get("settlement_currency") != "USDC"
        or raw.get("quote_currency") != "USDC"
        or raw.get("instrument_type") != "linear"
        or raw.get("price_index") != f"{underlying.lower()}_usdc"
        or not raw.get("is_active")
        or raw.get("state") != "open"
    ):
        return None
    right = {"call": "C", "put": "P"}.get(raw.get("option_type"))
    strike = number(raw.get("strike"))
    expiry = int(number(raw.get("expiration_timestamp")) / 1000)
    name = raw.get("instrument_name")
    if not name or right is None or strike <= 0 or expiry <= 0:
        return None
    return Option(name, underlying, expiry, strike, right)


def parse_ticker(name: str, raw: dict) -> Quote:
    iv = optional_float(raw.get("mark_iv"))
    return Quote(
        name=name,
        bid=number(raw.get("best_bid_price")),
        ask=number(raw.get("best_ask_price")),
        # JSON-RPC 'amount' is already base-coin units, not number of contracts.
        bid_size=max(0.0, number(raw.get("best_bid_amount"))),
        ask_size=max(0.0, number(raw.get("best_ask_amount"))),
        mark=number(raw.get("mark_price")),
        ts=number(raw.get("timestamp")) / 1000,
        iv=iv / 100 if iv is not None and iv > 0 else None,
        delta=optional_float((raw.get("greeks") or {}).get("delta")),
    )


@dataclass(frozen=True, slots=True)
class DeribitFees:
    """Standard taker fee in USDC per base unit; no fixed order charge."""

    taker_rate: float = 0.0003
    price_cap: float = 0.125

    def leg_fee(self, units: float, price: float, spot: float) -> float:
        return abs(units) * min(self.taker_rate * spot, self.price_cap * abs(price))


class DeribitVenue:
    name = "deribit"

    def __init__(self, client: DeribitClient | None = None, tickers: TickerStream | None = None):
        self.client = client or DeribitClient()
        self._idle = [tickers] if tickers is not None else []
        self._streams: dict[int, TickerStream] = {}  # one per expiry in use
        self._used: dict[int, int] = {}  # expiry -> request number of its last use
        self._requests = 0
        self._options: dict[str, list[Option]] = {}

    def _stream(self, expiry: int) -> TickerStream:
        """The expiry's own connection, so quoting two expiries per poll never resubscribes.

        An expiry not requested since this one's previous request has dropped out of the polls,
        so its connection is closed.
        """
        previous = self._used.get(expiry, 0)
        for other in [e for e, used in self._used.items() if used < previous]:
            del self._used[other]
            self._streams.pop(other).close()
        if expiry not in self._streams:
            self._streams[expiry] = self._idle.pop() if self._idle else TickerStream()
        self._requests += 1
        self._used[expiry] = self._requests
        return self._streams[expiry]

    @staticmethod
    def _underlying(underlying: str) -> str:
        if underlying not in {"BTC", "ETH"}:
            raise DeribitError("Deribit connector supports BTC and ETH linear USDC options only")
        return underlying

    def options(self, underlying: str) -> list[Option]:
        underlying = self._underlying(underlying)
        rows = self.client.call(
            "get_instruments",
            {
                "currency": "USDC",
                "kind": "option",
                "expired": "false",
            },
        )
        if not isinstance(rows, list):
            raise DeribitError("get_instruments: expected a list")
        options = [opt for raw in rows if (opt := parse_option(raw, underlying)) is not None]
        self._options[underlying] = options
        return options

    def spot(self, underlying: str) -> float:
        underlying = self._underlying(underlying)
        result = self.client.call("get_index_price", {"index_name": f"{underlying.lower()}_usdc"})
        value = number(result.get("index_price"))
        if value <= 0 or not math.isfinite(value):
            raise DeribitError(f"no valid USDC index price for {underlying}")
        return value

    def option_quotes(self, underlying: str, expiry: int) -> dict[str, Quote]:
        underlying = self._underlying(underlying)
        options = self._options.get(underlying)
        if options is None:
            options = self.options(underlying)
        names = [o.name for o in options if o.expiry == expiry]
        raw_quotes = self._stream(expiry).quotes(names)
        return {
            name: parse_ticker(name, raw)
            for name, raw in raw_quotes.items()
            if name in names and raw.get("state") == "open"
        }

    def costs(self) -> DeribitFees:
        return DeribitFees()

    def close(self) -> None:
        try:
            for stream in [*self._streams.values(), *self._idle]:
                stream.close()
        finally:
            self.client.close()
