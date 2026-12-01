from builders import quote

from crypto_straddle.market import OptionInstrument
from crypto_straddle.selection import SelectionRules, choose_strangle

NOW = 1_000_000.0
DAY = 86_400


def chain(expiry: int, strikes=(58_000, 59_000, 61_000, 62_000)):
    return [OptionInstrument(f"{expiry}-{k}-{t}", expiry, k, t) for k in strikes for t in ("C", "P")]


def liquid(instruments, **overrides):
    return {i.name: overrides.get(i.name, quote(i.name, 100, 105)) for i in instruments}


def test_picks_nearest_otm_call_and_put():
    insts = chain(int(NOW + DAY))
    s = choose_strangle(insts, lambda e: liquid(insts), spot=60_000, now=NOW)
    assert s is not None
    assert (s.call.strike, s.put.strike) == (61_000, 59_000)


def test_walks_outward_past_illiquid_strikes():
    expiry = int(NOW + DAY)
    insts = chain(expiry)
    thin = {f"{expiry}-61000-C": quote("x", 100, 105, size=0.0), f"{expiry}-59000-P": quote("y", 10, 100)}  # no size; 164% wide
    s = choose_strangle(insts, lambda e: liquid(insts, **thin), spot=60_000, now=NOW)
    assert (s.call.strike, s.put.strike) == (62_000, 58_000)


def test_skips_expiries_too_close_and_moves_to_next():
    soon, later = int(NOW + 3600), int(NOW + 2 * DAY)
    insts = chain(soon) + chain(later)
    asked = []

    def quotes(expiry):
        asked.append(expiry)
        return liquid(insts)

    s = choose_strangle(insts, quotes, spot=60_000, now=NOW, rules=SelectionRules(min_hours_to_expiry=6))
    assert s.expiry == later
    assert asked == [later]


def test_tries_next_expiry_when_first_has_no_pair_and_returns_none_if_nothing():
    first, second = int(NOW + DAY), int(NOW + 2 * DAY)
    insts = chain(first) + chain(second)
    dead = {i.name: quote(i.name, 0, 0) for i in chain(first)}
    s = choose_strangle(insts, lambda e: dead if e == first else liquid(insts), spot=60_000, now=NOW)
    assert s.expiry == second
    assert choose_strangle(insts, lambda e: {}, spot=60_000, now=NOW) is None
