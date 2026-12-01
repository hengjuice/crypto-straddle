"""Pick which strangle to trade right now."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass

from crypto_straddle.market import OptionInstrument, OptionQuote, Strangle


@dataclass(frozen=True, slots=True)
class SelectionRules:
    min_size: float = 0.01  # contracts visible on both sides of each leg
    max_leg_spread_pct: float = 0.25
    min_hours_to_expiry: float = 6.0  # skip expiries about to settle
    max_expiries: int = 4  # how many expiries to try before giving up


def tradable(quote: OptionQuote | None, rules: SelectionRules) -> bool:
    return (
        quote is not None
        and quote.two_sided
        and quote.bid_size >= rules.min_size
        and quote.ask_size >= rules.min_size
        and quote.spread_pct <= rules.max_leg_spread_pct
    )


def choose_strangle(
    instruments: Iterable[OptionInstrument],
    quotes_for_expiry: Callable[[int], Mapping[str, OptionQuote]],
    spot: float,
    now: float,
    rules: SelectionRules = SelectionRules(),
) -> Strangle | None:
    """Nearest tradable OTM call above spot and OTM put below spot, in the nearest eligible expiry.

    Within an expiry, strikes further from spot are tried when the nearest one is too thin
    or too wide. If an expiry has no tradable pair, the next one is tried. Quotes are
    fetched lazily, one expiry at a time.
    """
    by_expiry: dict[int, list[OptionInstrument]] = {}
    for inst in instruments:
        if inst.active and inst.expiry - now >= rules.min_hours_to_expiry * 3600:
            by_expiry.setdefault(inst.expiry, []).append(inst)

    for expiry in sorted(by_expiry)[: rules.max_expiries]:
        quotes = quotes_for_expiry(expiry)
        options = by_expiry[expiry]
        calls = sorted((i for i in options if i.kind == "C" and i.strike > spot), key=lambda i: i.strike)
        puts = sorted((i for i in options if i.kind == "P" and i.strike < spot), key=lambda i: -i.strike)
        call = next((i for i in calls if tradable(quotes.get(i.name), rules)), None)
        put = next((i for i in puts if tradable(quotes.get(i.name), rules)), None)
        if call is not None and put is not None:
            return Strangle(call, put, quotes[call.name], quotes[put.name])
    return None
