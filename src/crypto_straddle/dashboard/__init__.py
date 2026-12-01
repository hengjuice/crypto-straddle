"""Local web dashboard: follow paper runs live, replay finished runs and backtests."""

from crypto_straddle.dashboard.server import make_server, serve
from crypto_straddle.dashboard.store import RunStore

__all__ = ["RunStore", "make_server", "serve"]
