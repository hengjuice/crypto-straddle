from dataclasses import replace

import pytest
from builders import EXPIRY, snapshot, strangle

from crypto_straddle.execution import BrokerConfig, NoCosts, PaperBroker
from crypto_straddle.strategies import Decision, Side
from crypto_straddle.venues.derive import DeriveFees

DERIVE = BrokerConfig(costs=DeriveFees(), rebalance_band=0.0)
FREE = BrokerConfig(costs=NoCosts())


def test_long_buys_every_leg_at_the_ask_and_pays_per_leg_fees():
    broker = PaperBroker(DERIVE)
    s = snapshot(1.0)  # call 500/520, put 480/500, spot 60k
    broker._execute(s, s.package, 1.0, reason="signal")
    fill = broker.fills[-1]
    assert fill.price == 1020.0
    assert fill.fees == pytest.approx(2 * (0.5 + 18.0))
    assert broker.cash == pytest.approx(10_000 - 1020 - 37)
    assert broker.equity(s) == pytest.approx(broker.cash + 980)  # valued at the exit (bid) price


def test_short_receives_bids_and_is_valued_at_asks():
    broker = PaperBroker(FREE)
    s = snapshot(1.0)
    broker.rebalance(s, Decision(Side.SHORT, 0.2))
    assert broker.position < 0
    assert broker.fills[-1].price == 980.0
    assert broker.equity(s) == pytest.approx(broker.cash + broker.position * 1020.0)


def test_long_sizing_includes_variable_but_not_fixed_fees():
    broker = PaperBroker(DERIVE)
    target = broker.target_contracts(snapshot(1.0), Decision(Side.LONG, 0.3))
    assert target == pytest.approx(3000 / (1020 + 36))


def test_without_quotes_for_the_held_package_it_closes_at_its_own_last_quotes():
    broker = PaperBroker(FREE)
    old = strangle(call_bid=600, call_ask=620, put_bid=580, put_ask=600)
    new = strangle(62_000, 58_000, call_bid=50, call_ask=60, put_bid=40, put_ask=50)
    broker.rebalance(snapshot(1.0, package=old), Decision(Side.LONG, 0.1))
    held = broker.position
    fills = broker.sync(snapshot(2.0, package=new))
    assert broker.position == 0.0
    assert fills[0].reason == "roll" and fills[0].package_id == old.id
    assert fills[0].price == 1180.0  # the old package's bids, not the new one's 90
    assert broker.cash == pytest.approx(10_000 - held * 1220 + held * 1180)
    assert broker.stats.rolls == 1


def test_equity_never_values_a_position_with_another_package():
    broker = PaperBroker(FREE)
    old = strangle()
    broker.rebalance(snapshot(1.0, package=old), Decision(Side.LONG, 0.1))
    other = snapshot(
        2.0, package=strangle(62_000, 58_000, call_bid=1, call_ask=2, put_bid=1, put_ask=2)
    )
    assert broker.equity(other) == pytest.approx(broker.cash + broker.position * old.bid)


def test_band_skips_small_resizes_but_not_side_changes():
    broker = PaperBroker(BrokerConfig(costs=NoCosts(), rebalance_band=0.2))
    broker.rebalance(snapshot(1.0), Decision(Side.LONG, 0.30))
    first = broker.position
    broker.rebalance(snapshot(2.0), Decision(Side.LONG, 0.33))
    assert broker.position == first and broker.stats.skipped_by_band == 1
    broker.rebalance(snapshot(3.0), Decision(Side.SHORT, 0.1))
    assert broker.position < 0


def test_fills_capped_at_visible_size_but_final_close_is_not():
    broker = PaperBroker(FREE)
    thin = strangle(size=0.25)
    broker.rebalance(snapshot(1.0, package=thin), Decision(Side.LONG, 1.0))
    assert broker.position == pytest.approx(0.25)
    assert broker.stats.capped_by_size == 1
    broker.rebalance(snapshot(2.0, package=thin), Decision(Side.LONG, 1.0))
    broker.close_all(snapshot(3.0, package=strangle(size=0.1)))
    assert broker.position == 0.0
    assert broker.stats.forced_beyond_visible == 1


def test_flat_closes_and_one_sided_books_are_skipped():
    broker = PaperBroker(FREE)
    broker.rebalance(snapshot(1.0), Decision(Side.LONG, 0.1))
    broker.rebalance(snapshot(2.0, package=strangle(call_bid=0.0)), Decision.flat())
    assert broker.position > 0 and broker.stats.unquoted == 1
    broker.rebalance(snapshot(3.0), Decision.flat())
    assert broker.position == 0.0


OTHER = strangle(62_000, 58_000, call_bid=50, call_ask=60, put_bid=40, put_ask=50)


def moved(ts, held=None, spot=60_000):
    """A snapshot selecting OTHER that also quotes ``held``, if given."""
    quotes = tuple(leg.quote for leg in held.legs) if held else ()
    return replace(snapshot(ts, spot=spot, package=OTHER), quotes=quotes)


def test_position_keeps_its_strikes_and_trades_them_when_the_selection_moves():
    broker = PaperBroker(FREE)
    old = strangle()
    broker.rebalance(snapshot(1.0, package=old), Decision(Side.LONG, 0.1))
    held = broker.position
    now = strangle(call_bid=700, call_ask=720)
    broker.rebalance(moved(2.0, now), Decision(Side.LONG, 0.1))
    assert broker.position == held and len(broker.fills) == 1 and broker.stats.rolls == 0
    assert broker.view(moved(2.0, now)).package == now
    assert broker.equity(moved(2.0, now)) == pytest.approx(broker.cash + held * 1180)
    broker.rebalance(moved(3.0, now), Decision.flat())
    assert broker.position == 0.0
    assert (broker.fills[-1].package_id, broker.fills[-1].price) == (old.id, 1180)
    broker.rebalance(moved(4.0, now), Decision(Side.LONG, 0.1))
    assert broker.fills[-1].package_id == OTHER.id  # flat again: the current selection


def test_held_package_keeps_last_quotes_while_they_are_missing():
    broker = PaperBroker(FREE)
    old = strangle()
    broker.rebalance(snapshot(1.0, package=old), Decision(Side.SHORT, 0.1))
    held = broker.position
    no_ask = strangle(call_bid=0, call_ask=0)  # cannot price buying the call back
    for ts, package in ((2.0, None), (3.0, no_ask)):
        broker.rebalance(moved(ts, package), Decision.flat())
        assert broker.position == held and broker.held == old
    assert broker.stats.unquoted == 2 and broker.stats.rolls == 0
    broker.rebalance(moved(4.0, old), Decision.flat())
    assert broker.position == 0.0


def test_changing_side_closes_the_held_package_and_opens_the_selected_one():
    broker = PaperBroker(FREE)
    old = strangle()
    broker.rebalance(snapshot(1.0, package=old), Decision(Side.LONG, 0.1))
    broker.rebalance(moved(2.0, old), Decision(Side.SHORT, 0.1))
    assert [f.package_id for f in broker.fills] == [old.id, old.id, OTHER.id]
    assert broker.position < 0 and broker.held.id == OTHER.id


def test_remainder_below_the_minimum_trade_can_be_closed():
    broker = PaperBroker(FREE)
    s = snapshot(1.0)
    broker._execute(s, s.package, 0.0005, reason="signal")
    broker.rebalance(snapshot(2.0), Decision.flat())
    assert broker.position == 0.0 and broker.held is None


@pytest.mark.parametrize("side", [Side.LONG, Side.SHORT])
def test_position_settles_at_intrinsic_value_using_the_spot_nearest_expiry(side):
    broker = PaperBroker(FREE)
    old = strangle()  # 61000 call, 59000 put
    broker.rebalance(snapshot(EXPIRY - 5.0, package=old), Decision(side, 0.1))
    held, cash = broker.position, broker.cash
    broker.sync(moved(EXPIRY - 1.0, old, spot=61_300))
    [fill] = broker.sync(moved(EXPIRY + 3600.0, old, spot=70_000))
    assert (fill.reason, fill.price, fill.fees) == ("expiry", 300, 0.0)
    assert broker.cash == pytest.approx(cash + held * 300)
    assert broker.position == 0.0 and broker.stats.expired == 1
