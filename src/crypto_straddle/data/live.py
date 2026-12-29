"""Live snapshots from a venue, one per poll."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field

from crypto_straddle.core import Option, PerpQuote, Snapshot
from crypto_straddle.data.recording import RecordingWriter
from crypto_straddle.products.interface import MarketView, Product
from crypto_straddle.venues.interface import Venue

log = logging.getLogger(__name__)


class LiveFeed:
    """Combines a venue and a product: each :meth:`poll` returns the package to trade now."""

    def __init__(
        self,
        venue: Venue,
        product: Product,
        *,
        underlying: str = "BTC",
        instrument_refresh_seconds: float = 300.0,
        clock: Callable[[], float] = time.time,
        include_perpetual: bool = False,
    ) -> None:
        if include_perpetual and not hasattr(venue, "perpetual"):
            raise ValueError(f"venue {venue.name!r} does not provide perpetual quotes")
        self.include_perpetual = include_perpetual
        self.venue = venue
        self.product = product
        self.underlying = underlying
        self.instrument_refresh_seconds = instrument_refresh_seconds
        self.clock = clock
        self._options: list[Option] = []
        self._loaded_at: float | None = None

    def _options_stale(self, now: float) -> bool:
        if self._loaded_at is None or now - self._loaded_at >= self.instrument_refresh_seconds:
            return True
        # a listed expiry has passed: reload early, at most once a minute
        return any(o.expiry <= now for o in self._options) and now - self._loaded_at >= 60.0

    def poll(self) -> Snapshot | None:
        """A snapshot, or None if nothing passes the product's liquidity rules right now."""
        now = self.clock()
        if self._options_stale(now):
            self._options = self.venue.options(self.underlying)
            self._loaded_at = now
        spot = self.venue.spot(self.underlying)
        market = MarketView(
            self.underlying,
            spot,
            now,
            self._options,
            lambda e: self.venue.option_quotes(self.underlying, e),
        )
        package = self.product.select(market)
        if package is None:
            return None
        return Snapshot(
            ts=self.clock(),
            venue=self.venue.name,
            underlying=self.underlying,
            spot=spot,
            package=package,
            perp=self._perpetual() if self.include_perpetual else None,
        )

    def _perpetual(self) -> PerpQuote | None:
        """A failed perpetual request costs the hedge one step, not the whole options snapshot."""
        try:
            return self.venue.perpetual(self.underlying)  # type: ignore[attr-defined]
        except Exception as exc:
            log.warning("perpetual quote failed: %s: %s", type(exc).__name__, exc)
            return None

    def close(self) -> None:
        """Release persistent venue connections when supported by the adapter."""
        close = getattr(self.venue, "close", None)
        if close is not None:
            close()


@dataclass
class StreamStats:
    polls: int = 0
    snapshots: int = 0
    empty: int = 0  # polls where nothing was tradable
    errors: int = 0
    last_error: str | None = None
    stopped_early: bool = False
    recent_errors: list[str] = field(default_factory=list)


def stream(
    feed: LiveFeed,
    *,
    seconds: float,
    interval: float = 1.0,
    max_consecutive_errors: int = 5,
    recorder: RecordingWriter | None = None,
    stats: StreamStats | None = None,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> Iterator[Snapshot]:
    """Yield live snapshots for ``seconds`` of wall time.

    Each snapshot is recorded before it is yielded. After ``max_consecutive_errors`` failed
    polls the stream ends (``stats.stopped_early``) instead of raising, so callers can
    still save results.
    """
    stats = stats if stats is not None else StreamStats()
    started = clock()
    errors_in_a_row = 0
    while clock() - started < seconds:
        stats.polls += 1
        try:
            snap = feed.poll()
        except Exception as exc:  # network trouble, API errors
            stats.errors += 1
            errors_in_a_row += 1
            stats.last_error = f"{type(exc).__name__}: {exc}"
            stats.recent_errors = (stats.recent_errors + [stats.last_error])[-20:]
            log.warning("poll failed (%d in a row): %s", errors_in_a_row, stats.last_error)
            if errors_in_a_row >= max_consecutive_errors:
                stats.stopped_early = True
                return
            sleep(interval)
            continue
        errors_in_a_row = 0
        if snap is None:
            stats.empty += 1
        else:
            stats.snapshots += 1
            if recorder is not None:
                recorder.write(snap)
            yield snap
        sleep(interval)
