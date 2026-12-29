"""Small constructors for test data."""

from __future__ import annotations

from pathlib import Path

from crypto_straddle.core import Leg, Option, Package, Quote, Snapshot
from crypto_straddle.execution import NoCosts

FIXTURES = Path(__file__).parent / "fixtures"
SAMPLE = FIXTURES / "derive_btc_strangle_sample.jsonl"
EXPIRY = 2_000_000_000  # far in the future


def quote(
    name: str,
    bid: float,
    ask: float,
    size: float = 5.0,
    *,
    iv: float | None = 0.6,
    delta: float | None = None,
) -> Quote:
    return Quote(
        name=name,
        bid=bid,
        ask=ask,
        bid_size=size,
        ask_size=size,
        mark=(bid + ask) / 2,
        ts=1.0,
        iv=iv,
        delta=delta,
    )


def option(strike: float, right: str, expiry: int = EXPIRY) -> Option:
    return Option(f"BTC-X-{int(strike)}-{right}", "BTC", expiry, strike, right)


def strangle(
    call_strike: float = 61_000,
    put_strike: float = 59_000,
    *,
    call_bid: float = 500,
    call_ask: float = 520,
    put_bid: float = 480,
    put_ask: float = 500,
    size: float = 5.0,
    iv: float | None = 0.6,
    expiry: int = EXPIRY,
) -> Package:
    call, put = option(call_strike, "C", expiry), option(put_strike, "P", expiry)
    return Package(
        "strangle",
        (
            Leg(call, quote(call.name, call_bid, call_ask, size, iv=iv, delta=0.4)),
            Leg(put, quote(put.name, put_bid, put_ask, size, iv=iv, delta=-0.4)),
        ),
    )


def snapshot(ts: float, spot: float = 60_000, package: Package | None = None) -> Snapshot:
    return Snapshot(ts=ts, venue="test", underlying="BTC", spot=spot, package=package or strangle())


class FakeVenue:
    name = "fake"

    def __init__(self):
        self.option_loads = 0
        self.fail = False

    def spot(self, underlying):
        if self.fail:
            raise RuntimeError("down")
        return 60_000.0

    def options(self, underlying):
        self.option_loads += 1
        return [
            Option(f"{k}-{r}", underlying, EXPIRY, k, r)
            for k in (59_000, 61_000, 63_000)
            for r in ("C", "P")
        ]

    def option_quotes(self, underlying, expiry):
        return {
            f"{k}-{r}": quote(f"{k}-{r}", 100, 105)
            for k in (59_000, 61_000, 63_000)
            for r in ("C", "P")
        }

    def costs(self):
        return NoCosts()


class MovingVenue(FakeVenue):
    """Spot follows ``path``, one step per poll, then stays; option prices follow spot."""

    def __init__(self, path):
        super().__init__()
        self.path = list(path)
        self.now = self.path[0]

    def spot(self, underlying):
        self.now = self.path.pop(0) if self.path else self.now
        return float(self.now)

    def option_quotes(self, underlying, expiry):
        quotes = {}
        for k in (59_000, 61_000, 63_000):
            for right, intrinsic in (("C", self.now - k), ("P", k - self.now)):
                bid = 100 + max(0, intrinsic)
                quotes[f"{k}-{right}"] = quote(f"{k}-{right}", bid, bid + 5)
        return quotes


class Clock:
    def __init__(self, now=1_000_000.0):
        self.now = now

    def __call__(self):
        return self.now
