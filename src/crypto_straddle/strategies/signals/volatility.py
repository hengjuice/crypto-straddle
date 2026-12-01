"""Reusable signal building blocks."""

from __future__ import annotations

import math
from collections import deque

from crypto_straddle.core import SECONDS_PER_YEAR


class SpotHistory:
    """Recent spot prices with timestamps."""

    def __init__(self, keep_seconds: float = 6 * 3600) -> None:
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

    def window(self, seconds: float) -> list[tuple[float, float]]:
        if not self._points:
            return []
        cutoff = self._points[-1][0] - seconds
        return [p for p in self._points if p[0] >= cutoff]

    def realized_vol(self, window_seconds: float, min_points: int = 20) -> float | None:
        """Annualized realized vol from log returns, scaled by real elapsed time.

        Using elapsed time rather than a sample count keeps the estimate correct when
        polling is irregular.
        """
        points = self.window(window_seconds)
        if len(points) < min_points:
            return None
        elapsed = points[-1][0] - points[0][0]
        if elapsed <= 0:
            return None
        squared = sum(math.log(b[1] / a[1]) ** 2 for a, b in zip(points, points[1:]))
        return math.sqrt(squared / elapsed * SECONDS_PER_YEAR)
