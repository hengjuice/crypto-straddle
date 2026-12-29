"""Derive (formerly Lyra) as a :class:`~crypto_straddle.venues.interface.Venue`."""

from __future__ import annotations

from dataclasses import dataclass

from crypto_straddle.core import Option, PerpQuote, Quote
from crypto_straddle.core.quotes import optional_float
from crypto_straddle.venues.derive.client import DeriveClient, DeriveError
from crypto_straddle.venues.derive.parsing import expiry_label, number, parse_option, parse_ticker


@dataclass(frozen=True, slots=True)
class DeriveFees:
    """Per leg: ``base_fee + units * min(taker_rate * spot, price_cap * option_price)``.

    Defaults are the values Derive returned for BTC options ($0.50, 0.03%, 12.5%).
    Check the venue's current schedule before trusting results.
    """

    base_fee: float = 0.5
    taker_rate: float = 0.0003
    price_cap: float = 0.125

    def leg_fee(self, units: float, price: float, spot: float) -> float:
        units = abs(units)
        if units == 0:
            return 0.0
        return self.base_fee + units * min(self.taker_rate * spot, self.price_cap * abs(price))


class DeriveVenue:
    name = "derive"

    def __init__(self, client: DeriveClient | None = None, *, page_size: int = 500) -> None:
        self.client = client or DeriveClient()
        self.page_size = page_size

    def spot(self, underlying: str) -> float:
        for row in self.client.call("get_all_currencies"):
            if row.get("currency") == underlying:
                price = number(row.get("spot_price"))
                if price > 0:
                    return price
        raise DeriveError(f"no spot price for {underlying}")

    def options(self, underlying: str) -> list[Option]:
        found: list[Option] = []
        page = 1
        while True:
            result = self.client.call(
                "get_all_instruments",
                {
                    "currency": underlying,
                    "instrument_type": "option",
                    "expired": False,
                    "page": page,
                    "page_size": self.page_size,
                },
            )
            found.extend(
                opt
                for raw in result.get("instruments", [])
                if (opt := parse_option(raw)) is not None
            )
            pages = int((result.get("pagination") or {}).get("num_pages") or 1)
            if page >= pages:
                return found
            page += 1

    def option_quotes(self, underlying: str, expiry: int) -> dict[str, Quote]:
        result = self.client.call(
            "get_tickers",
            {
                "currency": underlying,
                "instrument_type": "option",
                "expiry_date": expiry_label(expiry),
            },
        )
        tickers = result.get("tickers", {}) if isinstance(result, dict) else {}
        return {name: parse_ticker(name, raw) for name, raw in tickers.items()}

    def perpetual(self, underlying: str) -> PerpQuote | None:
        """The ``<underlying>-PERP`` book. Derive's ``f`` is already an hourly funding rate."""
        result = self.client.call(
            "get_tickers", {"currency": underlying, "instrument_type": "perp"}
        )
        name = f"{underlying}-PERP"
        raw = (result.get("tickers") or {}).get(name) if isinstance(result, dict) else None
        if raw is None:
            return None
        return PerpQuote(parse_ticker(name, raw), optional_float(raw.get("f")))

    def costs(self) -> DeriveFees:
        return DeriveFees()
