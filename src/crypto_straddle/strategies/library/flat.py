"""Never trades. A zero line to compare other strategies against."""

from __future__ import annotations

from crypto_straddle.core import Snapshot
from crypto_straddle.strategies.interface import Context, Decision


class StayFlat:
    name = "flat"

    def decide(self, snap: Snapshot, context: Context) -> Decision:
        return Decision.flat()
