"""Download public Coinbase Exchange candles and build a Nautilus catalog."""

import argparse
import csv
import hashlib
import io
import json
import tempfile
import time
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from nautilus_trader.model import (
    Bar,
    BarType,
    Currency,
    CurrencyPair,
    InstrumentId,
    Price,
    Quantity,
    Symbol,
)
from nautilus_trader.persistence import ParquetDataCatalog

API = "https://api.exchange.coinbase.com"
INSTRUMENT_ID = InstrumentId.from_str("BTC-USD.COINBASE")
BAR_TYPE = BarType.from_str("BTC-USD.COINBASE-1-HOUR-LAST-EXTERNAL")


def utc_seconds(value: str) -> int:
    date = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if date.tzinfo is None:
        date = date.replace(tzinfo=UTC)
    if date.microsecond:
        raise ValueError("Date boundaries must use whole seconds")
    return int(date.timestamp())


def fetch(path: str, params: dict | None = None) -> bytes:
    url = API + path + ("?" + urlencode(params) if params else "")
    request = Request(url, headers={"User-Agent": "local-trading-research/0.1"})
    for attempt in range(5):
        try:
            with urlopen(request, timeout=30) as response:
                return response.read()
        except HTTPError as error:
            if error.code != 429 and error.code < 500:
                raise
            if attempt == 4:
                raise
        except (URLError, TimeoutError):
            if attempt == 4:
                raise
        time.sleep(2**attempt)
    raise RuntimeError("Request retry limit reached")


def normalize(pages: list[list], start: int, end: int) -> list[dict[str, str]]:
    """Filter API overhang, reject conflicts, validate OHLCV and require full coverage."""
    if start >= end or start % 3600 or end % 3600:
        raise ValueError("Require an increasing range aligned to UTC hours")
    by_time = {}
    for page in pages:
        if not isinstance(page, list):
            raise ValueError("Expected an array of Coinbase candles")
        for row in page:
            if len(row) != 6:
                raise ValueError(f"Invalid candle schema: {row}")
            timestamp = int(row[0])
            if not start <= timestamp < end:
                continue
            if timestamp % 3600:
                raise ValueError("Unaligned candle timestamp")
            low, high, opening, close, volume = [Decimal(str(v)) for v in row[1:]]
            if not all(v.is_finite() for v in (low, high, opening, close, volume)):
                raise ValueError("Non-finite candle value")
            if not (0 < low <= min(opening, close) <= max(opening, close) <= high):
                raise ValueError(f"Invalid OHLC at {timestamp}")
            if volume < 0:
                raise ValueError("Negative volume")
            values = (low, high, opening, close, volume)
            if timestamp in by_time and by_time[timestamp] != values:
                raise ValueError(f"Conflicting duplicate candle at {timestamp}")
            by_time[timestamp] = values
    missing = sorted(set(range(start, end, 3600)) - by_time.keys())
    if missing:
        raise ValueError(f"Missing {len(missing)} hourly candles; first missing: {missing[0]}")
    return [
        dict(zip(("start", "low", "high", "open", "close", "volume"), map(str, (t, *v))))
        for t, v in sorted(by_time.items())
    ]


def make_instrument(product: dict) -> CurrencyPair:
    price_step = Decimal(product["quote_increment"])
    size_step = Decimal(product["base_increment"])
    return CurrencyPair(
        instrument_id=INSTRUMENT_ID,
        raw_symbol=Symbol("BTC-USD"),
        base_currency=Currency.from_str("BTC"),
        quote_currency=Currency.from_str("USD"),
        price_precision=-price_step.as_tuple().exponent,
        size_precision=-size_step.as_tuple().exponent,
        price_increment=Price.from_str(str(price_step)),
        size_increment=Quantity.from_str(str(size_step)),
        ts_event=0,
        ts_init=0,
    )


def make_bars(rows: list[dict[str, str]], instrument: CurrencyPair) -> list[Bar]:
    bars = []
    for row in rows:
        # Candle timestamps from Coinbase are opens. OHLC is only known at the end.
        close_ns = (int(row["start"]) + 3600) * 1_000_000_000 - 1
        bars.append(
            Bar(
                bar_type=BAR_TYPE,
                open=Price(float(row["open"]), instrument.price_precision),
                high=Price(float(row["high"]), instrument.price_precision),
                low=Price(float(row["low"]), instrument.price_precision),
                close=Price(float(row["close"]), instrument.price_precision),
                volume=Quantity(float(row["volume"]), instrument.size_precision),
                ts_event=close_ns,
                ts_init=close_ns,
            )
        )
    return bars


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_dataset(path: Path) -> tuple[dict, list[dict[str, str]], dict]:
    manifest = json.loads((path / "manifest.json").read_text())
    for filename, expected in manifest["sha256"].items():
        if sha256(path / filename) != expected:
            raise ValueError(f"Dataset checksum mismatch: {filename}")
    with (path / "candles.csv").open(newline="") as file:
        rows = list(csv.DictReader(file))
    pages = [
        [[int(r["start"]), r["low"], r["high"], r["open"], r["close"], r["volume"]] for r in rows]
    ]
    rows = normalize(pages, manifest["start_unix"], manifest["end_unix_exclusive"])
    if len(rows) != manifest["candles"]:
        raise ValueError("Manifest candle count mismatch")
    product = json.loads((path / "product.json").read_text())
    return manifest, rows, product


def download(start: int, end: int, target: Path) -> dict:
    if start >= end or start % 3600 or end % 3600:
        raise ValueError("Require an increasing range aligned to UTC hours")
    if end > int(datetime.now(UTC).timestamp()) // 3600 * 3600:
        raise ValueError("Only completed hourly candles may be downloaded")
    if target.exists():
        raise FileExistsError(f"Dataset already exists: {target}; reuse it or choose another path")
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as temporary:
        stage = Path(temporary)
        raw_dir = stage / "raw"
        raw_dir.mkdir()
        product_raw = fetch("/products/BTC-USD")
        (stage / "product.json").write_bytes(product_raw)
        product = json.loads(product_raw)
        pages = []
        for number, cursor in enumerate(range(start, end, 299 * 3600)):
            stop = min(cursor + 299 * 3600, end)
            params = {
                "granularity": 3600,
                "start": datetime.fromtimestamp(cursor, UTC).isoformat(),
                "end": datetime.fromtimestamp(stop, UTC).isoformat(),
            }
            raw = fetch("/products/BTC-USD/candles", params)
            (raw_dir / f"page-{number:04}.json").write_bytes(raw)
            pages.append(json.loads(raw, parse_float=Decimal))
            print(f"Downloaded page {number + 1}", flush=True)
            time.sleep(0.2)
        rows = normalize(pages, start, end)
        text = io.StringIO(newline="")
        writer = csv.DictWriter(
            text, fieldnames=["start", "low", "high", "open", "close", "volume"]
        )
        writer.writeheader()
        writer.writerows(rows)
        (stage / "candles.csv").write_text(text.getvalue(), newline="")
        instrument = make_instrument(product)
        (stage / "catalog").mkdir()
        catalog = ParquetDataCatalog(str((stage / "catalog").resolve()))
        catalog.write_instruments([instrument])
        catalog.write_bars(make_bars(rows, instrument))
        # Close native references before moving the dataset on Windows.
        del catalog
        manifest = {
            "source": "Coinbase Exchange public REST API (not Advanced Trade)",
            "endpoint": API + "/products/BTC-USD/candles",
            "product": "BTC-USD",
            "granularity_seconds": 3600,
            "start_unix": start,
            "end_unix_exclusive": end,
            "downloaded_at": datetime.now(UTC).isoformat(),
            "candles": len(rows),
            "missing_candles": 0,
            "instrument_metadata": "current snapshot, not historical point-in-time rules",
            "sha256": {
                str(p.relative_to(stage)).replace("\\", "/"): sha256(p)
                for p in sorted(stage.rglob("*"))
                if p.is_file()
            },
        }
        (stage / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
        stage.rename(target)
    return manifest


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", default="2025-01-01")
    parser.add_argument("--end", default="2025-02-01", help="Exclusive UTC end")
    parser.add_argument("--output", type=Path, default=Path("data/coinbase/btc-usd-2025-01-1h"))
    args = parser.parse_args(argv)
    print(
        json.dumps(download(utc_seconds(args.start), utc_seconds(args.end), args.output), indent=2)
    )
