import pytest
from builders import snapshot, strangle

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
    assert fill.fees == pytest.approx(2 * (0.1 + 18.0))
    assert broker.cash == pytest.approx(10_000 - 1020 - 36.2)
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


def test_switching_package_closes_the_old_one_at_its_own_last_quotes():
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
