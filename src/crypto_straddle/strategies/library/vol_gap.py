"""Trade the gap between realized and implied volatility."""

from __future__ import annotations

from dataclasses import dataclass, field

from crypto_straddle.core import Snapshot
from crypto_straddle.strategies.interface import Context, Decision, Side


@dataclass
class VolGap:
    """Long the package when realized vol runs well above implied, short when well below.

    Implied vol is the venue's own per-option IV, so both sides are annualized on the
    same scale. Positions are held until the gap closes (hysteresis) rather than flipped
    on every wiggle, which keeps spread and fee costs down.
    """

    lookback_seconds: float = 900.0
    min_points: int = 30
    entry: float = 0.20  # relative gap needed to enter, e.g. realized 20% above implied
    long_size: float = 0.30
    short_size: float = 0.20
    max_spread_pct: float = 0.12
    min_hours_to_expiry: float = 12.0
    name: str = "vol-gap"
    _side: Side = field(default=Side.FLAT, init=False, repr=False)

    def decide(self, snap: Snapshot, context: Context) -> Decision:
        package = snap.package
        iv = package.iv
        rv = context.spot_history.realized_vol(self.lookback_seconds, self.min_points)
        hours = snap.hours_to_expiry
        if (
            iv is None
            or rv is None
            or package.spread_pct > self.max_spread_pct
            or (hours is not None and hours < self.min_hours_to_expiry)
        ):
            self._side = Side.FLAT
            return Decision.flat()
        gap = (rv - iv) / iv
        if (self._side is Side.LONG and gap <= 0) or (self._side is Side.SHORT and gap >= 0):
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
