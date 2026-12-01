"""Record, backtest and paper-trade option packages on crypto venues.

Package map:

- ``core``        venue-agnostic types: instruments, quotes, packages, snapshots
- ``venues``      exchange adapters (Derive today)
- ``products``    which package to trade (strangle, straddle)
- ``strategies``  whether to be long, short or flat
- ``data``        live feeds, recordings, historical sources
- ``execution``   paper broker and fee models
- ``engine``      the trading loop, results and metrics
- ``apps``        record / backtest / paper workflows used by the CLI
"""

__version__ = "0.2.0"
