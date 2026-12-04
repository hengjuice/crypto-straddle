import pytest
from builders import quote

from crypto_straddle.core import Option
from crypto_straddle.products import LiquidityRules, MarketView, Straddle, Strangle, make_product

NOW = 1_000_000.0
DAY = 86_400


def chain(expiry: int, strikes=(58_000, 59_000, 60_000, 61_000, 62_000)):
    return [Option(f"{expiry}-{k}-{r}", "BTC", expiry, k, r) for k in strikes for r in ("C", "P")]


def market(options, quotes_by_expiry, spot=60_000.0):
    return MarketView("BTC", spot, NOW, options, quotes_by_expiry)


def liquid(options, **overrides):
    return {o.name: overrides.get(o.name, quote(o.name, 100, 105)) for o in options}


def test_strangle_picks_nearest_otm_call_and_put():
    opts = chain(int(NOW + DAY))
    p = Strangle().select(market(opts, lambda e: liquid(opts), spot=60_500))
    assert [leg.instrument.strike for leg in p.legs] == [61_000, 60_000]
    assert p.kind == "strangle"


def test_strangle_walks_outward_past_illiquid_strikes():
    expiry = int(NOW + DAY)
    opts = chain(expiry)
    thin = {
        f"{expiry}-61000-C": quote("x", 100, 105, size=0.0),
        f"{expiry}-59000-P": quote("y", 10, 100),
    }  # no size; 164% wide
    p = Strangle().select(market(opts, lambda e: liquid(opts, **thin)))
    assert [leg.instrument.strike for leg in p.legs] == [62_000, 58_000]


def test_strangle_skips_near_expiries_and_fetches_quotes_lazily():
    soon, later = int(NOW + 3600), int(NOW + 2 * DAY)
    opts = chain(soon) + chain(later)
    asked = []

    def quotes(expiry):
        asked.append(expiry)
        return liquid(opts)

    p = Strangle(LiquidityRules(min_hours_to_expiry=6)).select(market(opts, quotes))
    assert p.expiry == later
    assert asked == [later]


def test_strangle_moves_to_next_expiry_and_returns_none_when_nothing_trades():
    first, second = int(NOW + DAY), int(NOW + 2 * DAY)
    opts = chain(first) + chain(second)
    dead = {o.name: quote(o.name, 0, 0) for o in chain(first)}
    p = Strangle().select(market(opts, lambda e: dead if e == first else liquid(opts)))
    assert p.expiry == second
    assert Strangle().select(market(opts, lambda e: {})) is None


def test_straddle_uses_the_tradable_strike_nearest_spot():
    expiry = int(NOW + DAY)
    opts = chain(expiry)
    p = Straddle().select(market(opts, lambda e: liquid(opts), spot=60_400))
    assert [leg.instrument.strike for leg in p.legs] == [60_000, 60_000]
    thin = {f"{expiry}-60000-P": quote("x", 100, 105, size=0.0)}
    p = Straddle().select(market(opts, lambda e: liquid(opts, **thin), spot=60_400))
    assert [leg.instrument.strike for leg in p.legs] == [61_000, 61_000]


def test_registry():
    assert isinstance(make_product("straddle"), Straddle)
    with pytest.raises(ValueError, match="unknown product"):
        make_product("butterfly")
