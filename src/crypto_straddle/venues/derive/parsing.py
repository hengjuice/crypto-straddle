"""Convert Derive's API payloads into core types."""

from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any

from crypto_straddle.core import Option, Quote
from crypto_straddle.core.quotes import optional_float


def number(value: Any) -> float:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return 0.0
    return out if math.isfinite(out) else 0.0


def expiry_label(expiry: int) -> str:
    """Derive groups tickers by expiry date, written YYYYMMDD in UTC."""
    return datetime.fromtimestamp(expiry, tz=timezone.utc).strftime("%Y%m%d")


def parse_option(raw: dict[str, Any]) -> Option | None:
    details = raw.get("option_details") or {}
    right = str(details.get("option_type") or "").upper()[:1]
    expiry = int(number(details.get("expiry")))
    strike = number(details.get("strike"))
    if right not in {"C", "P"} or expiry <= 0 or strike <= 0:
        return None
    return Option(
        name=str(raw["instrument_name"]),
        underlying=str(raw.get("base_currency") or str(raw["instrument_name"]).split("-")[0]),
        expiry=expiry,
        strike=strike,
        right=right,
        active=bool(raw.get("is_active", False)),
    )


def parse_ticker(name: str, raw: dict[str, Any]) -> Quote:
    """Derive tickers use one-letter keys: b/a bid/ask, B/A sizes, M mark, t time in ms."""
    pricing = raw.get("option_pricing") or {}
    return Quote(
        name=name,
        bid=number(raw.get("b")),
        ask=number(raw.get("a")),
        bid_size=number(raw.get("B")),
        ask_size=number(raw.get("A")),
        mark=number(raw.get("M")),
        ts=number(raw.get("t")) / 1000.0,
        iv=optional_float(pricing.get("i")),
        delta=optional_float(pricing.get("d")),
    )
