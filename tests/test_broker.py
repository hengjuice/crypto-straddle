import pytest
from builders import snapshot, strangle

from crypto_straddle.broker import BrokerConfig, CostModel, PaperBroker
from crypto_straddle.strategy import Decision, Side

NO_COSTS = CostModel(base_fee=0.0, taker_rate=0.0, price_cap=0.0)


def test_long_buys_both_legs_at_the_ask_and_pays_derive_style_fees():
    broker = PaperBroker(BrokerConfig(rebalance_band=0.0))
    s = snapshot(1.0)  # call 500/520, put 480/500, spot 60k
    broker._execute(s.ts, s.strangle, 1.0, s.spot, reason="signal")
    # per leg: $0.50 base + min(0.03% * 60k = $18, 12.5% * price) = $18.50
    assert broker.fills[-1].price == 1020.0
    assert broker.fills[-1].fees == pytest.approx(37.0)
    assert broker.cash == pytest.approx(10_000 - 1020 - 37)
    assert broker.equity(s) == pytest.approx(broker.cash + 980)  # marked at the bid


def test_fee_cap_applies_to_cheap_options():
    costs = CostModel()
    assert costs.leg_fee(2.0, price=40.0, spot=60_000) == pytest.approx(0.5 + 2 * 5.0)  # 12.5% of $40 < $18


def test_short_receives_bids_and_is_marked_at_asks():
    broker = PaperBroker(BrokerConfig(costs=NO_COSTS))
    s = snapshot(1.0)
    broker.rebalance(s, Decision(Side.SHORT, 0.2))
    assert broker.position < 0
    assert broker.fills[-1].price == 980.0
    assert broker.equity(s) == pytest.approx(broker.cash + broker.position * 1020.0)


def test_long_sizing_includes_variable_fees():
    broker = PaperBroker(BrokerConfig())
    target = broker.target_contracts(snapshot(1.0), Decision(Side.LONG, 0.3))
    assert target == pytest.approx(3000 / (1020 + 36))


def test_roll_closes_old_strangle_at_its_last_quotes_not_the_new_ones():
    broker = PaperBroker(BrokerConfig(costs=NO_COSTS))
    old = strangle(call_bid=600, call_ask=620, put_bid=580, put_ask=600)
    new = strangle(62_000, 58_000, call_bid=50, call_ask=60, put_bid=40, put_ask=50)
    broker.rebalance(snapshot(1.0, s=old), Decision(Side.LONG, 0.1))
    held = broker.position
    fills = broker.sync(snapshot(2.0, s=new))
    assert broker.position == 0.0
    assert fills[0].reason == "roll" and fills[0].strangle_id == old.id
    assert fills[0].price == 1180.0  # old bids, not the new strangle's 90
    assert broker.cash == pytest.approx(10_000 - held * 1220 + held * 1180)
    assert broker.stats.rolls == 1


def test_equity_never_values_a_position_with_another_strangle():
    broker = PaperBroker(BrokerConfig(costs=NO_COSTS))
    old = strangle()
    broker.rebalance(snapshot(1.0, s=old), Decision(Side.LONG, 0.1))
    other = snapshot(2.0, s=strangle(62_000, 58_000, call_bid=1, call_ask=2, put_bid=1, put_ask=2))
    assert broker.equity(other) == pytest.approx(broker.cash + broker.position * old.bid)


def test_band_skips_small_resizes_but_not_side_changes():
    broker = PaperBroker(BrokerConfig(rebalance_band=0.2, costs=NO_COSTS))
    broker.rebalance(snapshot(1.0), Decision(Side.LONG, 0.30))
    first = broker.position
    broker.rebalance(snapshot(2.0), Decision(Side.LONG, 0.33))
    assert broker.position == first and broker.stats.skipped_by_band == 1
    broker.rebalance(snapshot(3.0), Decision(Side.SHORT, 0.1))
    assert broker.position < 0


def test_fills_capped_at_visible_size_but_final_close_is_not():
    broker = PaperBroker(BrokerConfig(costs=NO_COSTS))
    thin = strangle(size=0.25)
    broker.rebalance(snapshot(1.0, s=thin), Decision(Side.LONG, 1.0))
    assert broker.position == pytest.approx(0.25)
    assert broker.stats.capped_by_size == 1
    broker.rebalance(snapshot(2.0, s=thin), Decision(Side.LONG, 1.0))
    broker.close_all(snapshot(3.0, s=strangle(size=0.1)))
    assert broker.position == 0.0
    assert broker.stats.forced_beyond_visible == 1


def test_flat_decision_closes_and_one_sided_book_is_skipped():
    broker = PaperBroker(BrokerConfig(costs=NO_COSTS))
    broker.rebalance(snapshot(1.0), Decision(Side.LONG, 0.1))
    one_sided = strangle(call_bid=0.0)
    broker.rebalance(snapshot(2.0, s=one_sided), Decision.flat())
    assert broker.position > 0 and broker.stats.unquoted == 1
    broker.rebalance(snapshot(3.0), Decision.flat())
    assert broker.position == 0.0
