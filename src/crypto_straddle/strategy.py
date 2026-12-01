"""Strategies decide whether to be long, short or flat the current strangle."""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field
from enum import Enum
from typing import Protocol

from crypto_straddle.market import SECONDS_PER_YEAR, Snapshot


class Side(str, Enum):
    LONG = "LONG"
    SHORT = "SHORT"
    FLAT = "FLAT"


@dataclass(frozen=True, slots=True)
class Decision:
    side: Side
    size: float = 0.0  # fraction of starting capital to commit, 0..1

    @classmethod
    def flat(cls) -> Decision:
        return cls(Side.FLAT, 0.0)


class SpotHistory:
    """Recent BTC spot prices with their timestamps."""

    def __init__(self, keep_seconds: float = 3600.0) -> None:
        self.keep_seconds = keep_seconds
        self._points: deque[tuple[float, float]] = deque()

    def add(self, ts: float, spot: float) -> None:
        if spot <= 0 or (self._points and ts <= self._points[-1][0]):
            return
        self._points.append((ts, spot))
        while self._points and ts - self._points[0][0] > self.keep_seconds:
            self._points.popleft()

    def __len__(self) -> int:
        return len(self._points)

    def realized_vol(self, window_seconds: float, min_points: int = 20) -> float | None:
        """Annualized realized vol from log returns over the last ``window_seconds``.

        Uses actual elapsed time, so irregular polling does not bias the estimate.
        """
        if not self._points:
            return None
        cutoff = self._points[-1][0] - window_seconds
        window = [p for p in self._points if p[0] >= cutoff]
        if len(window) < min_points:
            return None
        elapsed = window[-1][0] - window[0][0]
        if elapsed <= 0:
            return None
        squared = sum(math.log(b[1] / a[1]) ** 2 for a, b in zip(window, window[1:]))
        return math.sqrt(squared / elapsed * SECONDS_PER_YEAR)


class Strategy(Protocol):
    name: str

    def decide(self, snap: Snapshot, history: SpotHistory) -> Decision: ...


class StayFlat:
    """Never trades. Useful as a zero line."""

    name = "flat"

    def decide(self, snap: Snapshot, history: SpotHistory) -> Decision:
        return Decision.flat()


@dataclass
class VolGap:
    """Trade the gap between realized and implied volatility.

    Implied vol comes from the venue's own per-option IVs, so it is already on the same
    annualized scale as realized vol (unlike comparing a raw premium to spot moves).
    Enter when the gap is wider than ``entry``; exit only once it closes (hysteresis),
    which keeps turnover - and spread paid - down.
    """

    lookback_seconds: float = 900.0
    min_points: int = 30
    entry: float = 0.20  # relative gap, e.g. realized 20% above implied
    long_size: float = 0.30
    short_size: float = 0.20
    max_spread_pct: float = 0.12
    min_hours_to_expiry: float = 12.0
    name: str = "vol-gap"
    _side: Side = field(default=Side.FLAT, init=False, repr=False)

    def decide(self, snap: Snapshot, history: SpotHistory) -> Decision:
        strangle = snap.strangle
        iv = strangle.iv
        rv = history.realized_vol(self.lookback_seconds, self.min_points)
        if (
            iv is None
            or rv is None
            or strangle.spread_pct > self.max_spread_pct
            or snap.hours_to_expiry < self.min_hours_to_expiry
        ):
            self._side = Side.FLAT
            return Decision.flat()
        gap = (rv - iv) / iv
        if self._side is Side.LONG and gap <= 0:
            self._side = Side.FLAT
        elif self._side is Side.SHORT and gap >= 0:
            self._side = Side.FLAT
        if self._side is Side.FLAT:
            if gap > self.entry:
                self._side = Side.LONG
            elif gap < -self.entry:
                self._side = Side.SHORT
        if self._side is Side.LONG:
            return Decision(Side.LONG, self.long_size)
        if self._side is Side.SHORT:
            return Decision(Side.SHORT, self.short_size)
        return Decision.flat()


STRATEGIES = {"vol-gap": VolGap, "flat": StayFlat}


def make_strategy(name: str) -> Strategy:
    try:
        return STRATEGIES[name]()
    except KeyError:
        raise ValueError(f"unknown strategy {name!r}; choose from {sorted(STRATEGIES)}") from None
