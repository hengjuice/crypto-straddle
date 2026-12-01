"""Client for Derive's public (no-account) market data API.

Docs: https://docs.derive.xyz  — every public method is a JSON POST to ``{base}/{method}``.
"""

from __future__ import annotations

import math
import os
import time
from datetime import datetime, timezone
from typing import Any

import httpx

from crypto_straddle.market import OptionInstrument, OptionQuote

DEFAULT_BASE_URL = os.environ.get("DERIVE_API_URL", "https://api.derive.xyz/v3/public")
RETRYABLE_STATUS = {408, 425, 429, 500, 502, 503, 504, 520, 521, 522, 524}


class DeriveError(RuntimeError):
    """The API answered, but with an error or an unexpected shape."""


def _num(value: Any) -> float:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return 0.0
    return out if math.isfinite(out) else 0.0


def _num_or_none(value: Any) -> float | None:
    if value is None:
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def expiry_label(expiry: int) -> str:
    """Derive groups tickers by expiry date, written YYYYMMDD in UTC."""
    return datetime.fromtimestamp(expiry, tz=timezone.utc).strftime("%Y%m%d")


def parse_instrument(raw: dict[str, Any]) -> OptionInstrument | None:
    details = raw.get("option_details") or {}
    kind = str(details.get("option_type") or "").upper()[:1]
    expiry = int(_num(details.get("expiry")))
    strike = _num(details.get("strike"))
    if kind not in {"C", "P"} or expiry <= 0 or strike <= 0:
        return None
    return OptionInstrument(
        name=str(raw["instrument_name"]),
        expiry=expiry,
        strike=strike,
        kind=kind,
        active=bool(raw.get("is_active", False)),
    )


def parse_ticker(name: str, raw: dict[str, Any]) -> OptionQuote:
    """Derive tickers use one-letter keys: b/a bid/ask, B/A sizes, M mark, t time in ms."""
    pricing = raw.get("option_pricing") or {}
    return OptionQuote(
        name=name,
        bid=_num(raw.get("b")),
        ask=_num(raw.get("a")),
        bid_size=_num(raw.get("B")),
        ask_size=_num(raw.get("A")),
        mark=_num(raw.get("M")),
        ts=_num(raw.get("t")) / 1000.0,
        iv=_num_or_none(pricing.get("i")),
        delta=_num_or_none(pricing.get("d")),
    )


class DeriveClient:
    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        *,
        timeout: float = 10.0,
        attempts: int = 3,
        backoff: float = 0.5,
        transport: httpx.BaseTransport | None = None,
        sleep=time.sleep,
    ) -> None:
        self._http = httpx.Client(base_url=base_url.rstrip("/") + "/", timeout=timeout, transport=transport)
        self._attempts = max(1, attempts)
        self._backoff = backoff
        self._sleep = sleep

    def close(self) -> None:
        self._http.close()

    def call(self, method: str, params: dict[str, Any] | None = None) -> Any:
        last_problem = "no attempt made"
        for attempt in range(self._attempts):
            if attempt:
                self._sleep(self._backoff * 2 ** (attempt - 1))
            try:
                response = self._http.post(method, json=params or {})
            except httpx.TransportError as exc:
                last_problem = f"{type(exc).__name__}: {exc}"
                continue
            if response.status_code in RETRYABLE_STATUS:
                last_problem = f"HTTP {response.status_code}"
                continue
            if response.status_code != 200:
                raise DeriveError(f"{method}: HTTP {response.status_code}: {response.text[:200]}")
            payload = response.json()
            if payload.get("error"):
                raise DeriveError(f"{method}: {payload['error']}")
            if "result" not in payload:
                raise DeriveError(f"{method}: response has no result")
            return payload["result"]
        raise DeriveError(f"{method} failed after {self._attempts} attempts ({last_problem})")

    def spot(self, currency: str = "BTC") -> float:
        for row in self.call("get_all_currencies"):
            if row.get("currency") == currency:
                price = _num(row.get("spot_price"))
                if price > 0:
                    return price
        raise DeriveError(f"no spot price for {currency}")

    def option_instruments(self, currency: str = "BTC", *, page_size: int = 500) -> list[OptionInstrument]:
        found: list[OptionInstrument] = []
        page = 1
        while True:
            result = self.call(
                "get_all_instruments",
                {"currency": currency, "instrument_type": "option", "expired": False, "page": page, "page_size": page_size},
            )
            for raw in result.get("instruments", []):
                parsed = parse_instrument(raw)
                if parsed is not None:
                    found.append(parsed)
            pages = int((result.get("pagination") or {}).get("num_pages") or 1)
            if page >= pages:
                return found
            page += 1

    def option_quotes(self, expiry: int, currency: str = "BTC") -> dict[str, OptionQuote]:
        result = self.call(
            "get_tickers",
            {"currency": currency, "instrument_type": "option", "expiry_date": expiry_label(expiry)},
        )
        tickers = result.get("tickers", {}) if isinstance(result, dict) else {}
        return {name: parse_ticker(name, raw) for name, raw in tickers.items()}
