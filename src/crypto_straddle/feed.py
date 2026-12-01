"""Turn the Derive API into a stream of snapshots, and save/load recordings."""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

from crypto_straddle.derive import DeriveClient
from crypto_straddle.market import OptionInstrument, OptionQuote, Snapshot
from crypto_straddle.selection import SelectionRules, choose_strangle

log = logging.getLogger(__name__)


class LiveFeed:
    """Builds one snapshot per call to :meth:`poll` from live public data."""

    def __init__(
        self,
        client: DeriveClient,
        *,
        currency: str = "BTC",
        rules: SelectionRules = SelectionRules(),
        instrument_refresh_seconds: float = 300.0,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.client = client
        self.currency = currency
        self.rules = rules
        self.instrument_refresh_seconds = instrument_refresh_seconds
        self.clock = clock
        self._instruments: list[OptionInstrument] = []
        self._loaded_at: float | None = None

    def _instruments_due(self, now: float) -> bool:
        if self._loaded_at is None:
            return True
        if now - self._loaded_at >= self.instrument_refresh_seconds:
            return True
        # an expiry we know about has passed: the list is stale, reload (at most once a minute)
        passed = any(i.expiry <= now for i in self._instruments)
        return passed and now - self._loaded_at >= 60.0

    def poll(self) -> Snapshot | None:
        """Return a snapshot, or None if no strangle passes the liquidity rules right now."""
        now = self.clock()
        if self._instruments_due(now):
            self._instruments = self.client.option_instruments(self.currency)
            self._loaded_at = now
        spot = self.client.spot(self.currency)
        cache: dict[int, dict[str, OptionQuote]] = {}

        def quotes_for(expiry: int) -> dict[str, OptionQuote]:
            if expiry not in cache:
                cache[expiry] = self.client.option_quotes(expiry, self.currency)
            return cache[expiry]

        strangle = choose_strangle(self._instruments, quotes_for, spot, now, self.rules)
        if strangle is None:
            return None
        return Snapshot(ts=self.clock(), spot=spot, strangle=strangle)


@dataclass
class StreamStats:
    polls: int = 0
    snapshots: int = 0
    empty: int = 0  # polls where nothing was tradable
    errors: int = 0
    last_error: str | None = None
    stopped_early: bool = False
    error_log: list[str] = field(default_factory=list)


def stream(
    feed: LiveFeed,
    *,
    seconds: float,
    interval: float = 1.0,
    max_consecutive_errors: int = 5,
    save_to: Path | None = None,
    stats: StreamStats | None = None,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> Iterator[Snapshot]:
    """Yield snapshots for ``seconds`` of wall time, appending each to ``save_to`` first.

    Each snapshot is written to disk before anything uses it, so a crash never loses
    what was already recorded. After ``max_consecutive_errors`` failed polls in a row the
    stream ends (``stats.stopped_early``) instead of raising, so callers can still save
    their results.
    """
    stats = stats if stats is not None else StreamStats()
    out = None
    if save_to is not None:
        save_to.parent.mkdir(parents=True, exist_ok=True)
        out = save_to.open("a", encoding="utf-8")
    started = clock()
    errors_in_a_row = 0
    try:
        while clock() - started < seconds:
            stats.polls += 1
            try:
                snap = feed.poll()
            except Exception as exc:  # network trouble, API errors
                stats.errors += 1
                errors_in_a_row += 1
                stats.last_error = f"{type(exc).__name__}: {exc}"
                stats.error_log = (stats.error_log + [stats.last_error])[-20:]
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
                if out is not None:
                    out.write(json.dumps(snap.to_record()) + "\n")
                    out.flush()
                yield snap
            sleep(interval)
    finally:
        if out is not None:
            out.close()


def load_snapshots(path: Path) -> list[Snapshot]:
    """Read a recording made by :func:`stream` (JSON lines). Blank lines are ignored."""
    snapshots = []
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                snapshots.append(Snapshot.from_record(json.loads(line)))
    return snapshots
