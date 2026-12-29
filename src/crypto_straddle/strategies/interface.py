"""Strategies decide *whether* to be long, short or flat a package.

``snapshot.package`` is the package held while a position is open, and the product's current
selection otherwise.

To add a strategy: create ``library/<name>.py`` with a class that has ``name`` and
``decide(snapshot, context)``, then register it in ``strategies/__init__.py``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Protocol

from crypto_straddle.core import Snapshot
from crypto_straddle.strategies.signals.volatility import SpotHistory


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


@dataclass
class Context:
    """State the engine maintains for strategies, shared across snapshots."""

    spot_history: SpotHistory = field(default_factory=SpotHistory)
    position: float = 0.0  # current package contracts held (negative = short)

    def update(self, snap: Snapshot, position: float) -> None:
        self.spot_history.add(snap.ts, snap.spot)
        self.position = position


class Strategy(Protocol):
    name: str

    def decide(self, snap: Snapshot, context: Context) -> Decision: ...
