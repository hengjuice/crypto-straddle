from dataclasses import replace

import pytest
from builders import option, quote, snapshot, strangle

from crypto_straddle.apps import backtest
from crypto_straddle.core import Leg, Package
from crypto_straddle.engine import run
from crypto_straddle.execution import BrokerConfig, NoCosts, PaperBroker
from crypto_straddle.execution.margin import (
    ceil_to_lot,
    floor_to_lot,
    package_lot,
    package_margin,
)
from crypto_straddle.strategies import Decision, Side
from crypto_straddle.venues import rules_for
from crypto_straddle.venues.deribit import DeribitFees, DeribitRules

RULES = DeribitRules()
FREE = BrokerConfig(costs=NoCosts(), rules=RULES, rebalance_band=0.0)
DERIBIT = replace(FREE, costs=DeribitFees())


def test_documented_margin_formulas_for_btc_and_eth():
    call, put = option(61_000, "C"), option(59_000, "P")
    # BTC call: (0.15 - 1000/60000) * 60000 + mark
    assert RULES.initial_margin(call, 60_000, 510) == pytest.approx(8_000 + 510)
    assert RULES.initial_margin(put, 60_000, 490) == pytest.approx(8_000 + 490)
    assert RULES.maintenance_margin(call, 60_000, 510) == pytest.approx(4_500 + 510)
    assert RULES.maintenance_margin(put, 60_000, 490) == pytest.approx(0.075 * 59_000 + 490)
    # Far OTM: the floors, on the index for calls and on the strike for puts.
    assert RULES.initial_margin(option(90_000, "C"), 60_000, 5) == pytest.approx(6_005)
    assert RULES.initial_margin(option(40_000, "P"), 60_000, 5) == pytest.approx(4_005)
    eth_call = replace(option(3_000, "C"), underlying="ETH")
    eth_put = replace(option(1_500, "P"), underlying="ETH")
    assert RULES.initial_margin(eth_call, 3_000, 100) == pytest.approx(700)
    assert RULES.maintenance_margin(eth_call, 3_000, 100) == pytest.approx(400)
    assert RULES.initial_margin(eth_put, 3_000, 1) == pytest.approx(0.13 * 1_500 + 1)


def test_liquidation_fee_is_capped_by_the_option_price():
    assert RULES.liquidation_fee(2, 1_000, 60_000) == pytest.approx(228)
    assert RULES.liquidation_fee(2, 100, 60_000) == pytest.approx(50)


def test_lot_rounding_and_registry():
    assert RULES.lot("BTC") == 0.01 and RULES.lot("ETH") == 0.1
    with pytest.raises(ValueError, match="SOL"):
        RULES.lot("SOL")
    assert floor_to_lot(0.03, 0.01) == pytest.approx(0.03)
    assert floor_to_lot(-0.039, 0.01) == pytest.approx(-0.03)
    assert ceil_to_lot(0.031, 0.01) == pytest.approx(0.04)
    assert isinstance(rules_for("deribit"), DeribitRules)
    assert rules_for("derive") is None


def test_package_lot_and_margin_follow_leg_ratios():
    legs = strangle().legs
    assert package_lot(RULES, Package("x", (replace(legs[0], ratio=0.5), legs[1]))) == 0.02
    assert package_lot(RULES, Package("x", (legs[0], replace(legs[1], ratio=-2.0)))) == 0.01
    spread = Package("spread", (legs[0], replace(legs[1], ratio=-2.0)))
    put_margin = RULES.initial_margin(legs[1].instrument, 60_000, legs[1].quote.mark)
    assert package_margin(RULES, spread, 60_000, short=False, initial=True) == 2 * put_margin


def test_orders_are_whole_lots_and_too_small_orders_are_skipped():
    broker = PaperBroker(FREE)
    broker.rebalance(snapshot(1.0), Decision(Side.LONG, 0.1))  # wants 1000/1020 = 0.98039
    assert broker.position == pytest.approx(0.98)
    broker.rebalance(snapshot(2.0, package=strangle(size=0.057)), Decision.flat())
    assert broker.position == pytest.approx(0.93)  # visible size rounds down to 0.05
    small = PaperBroker(replace(FREE, capital=10.0))
    small.rebalance(snapshot(1.0), Decision(Side.LONG, 1.0))
    assert small.fills == [] and small.stats.below_min_lot == 1


def test_short_is_limited_by_initial_margin():
    broker = PaperBroker(DERIBIT)
    snap = snapshot(1.0)
    broker.rebalance(snap, Decision(Side.SHORT, 0.2))  # premium alone would allow 1.96
    margin = package_margin(RULES, snap.package, snap.spot, short=True, initial=True)
    assert broker.stats.capped_by_margin == 1
    assert -broker.position * margin <= broker.margin_balance()
    assert (-broker.position + 0.01) * margin > broker.margin_balance()


def test_initial_margin_shortfall_blocks_increases_without_forcing_a_reduction():
    broker = PaperBroker(DERIBIT)
    broker.rebalance(snapshot(1.0), Decision(Side.SHORT, 0.2))
    before = broker.position
    dearer = strangle(call_bid=900, call_ask=920)
    snap = snapshot(2.0, package=dearer)
    assert broker.liquidate(snap) == []
    assert broker.rebalance(snap, Decision(Side.SHORT, 0.2)) == []
    assert broker.position == before


def hold_short(contracts, package, **config):
    broker = PaperBroker(replace(DERIBIT, **config))
    broker._execute(snapshot(1.0), strangle(), -contracts, reason="signal")
    return broker, snapshot(2.0, spot=66_000, package=package)


def test_liquidation_buys_back_the_fewest_lots_that_restore_margin():
    broker, snap = hold_short(
        0.7, strangle(call_bid=7_000, call_ask=7_100, put_bid=90, put_ask=100)
    )
    broker.sync(snap)
    margin = package_margin(RULES, snap.package, snap.spot, short=True, initial=False)
    assert 0.7 * margin > broker.margin_balance()
    cash = broker.cash
    (fill,) = broker.liquidate(snap)
    assert fill.reason == "liquidation" and 0 < fill.contracts < 0.7
    assert -broker.position * margin <= broker.margin_balance()
    trading = 19.8 + 12.5  # 0.03% of index; 12.5% of the cheap put
    liquidation = 125.4 + 25.0  # 0.19% of index; 25% of the cheap put
    assert fill.fees == pytest.approx(fill.contracts * (trading + liquidation))
    # One lot fewer would not have been enough.
    fewer = fill.contracts - 0.01
    assert (0.7 - fewer) * margin > cash - fewer * (fill.price + trading + liquidation)
    assert broker.liquidate(snap) == [] and broker.stats.liquidations == 1


def test_thin_book_liquidates_over_several_snapshots():
    crash = strangle(call_bid=7_000, call_ask=7_100, put_bid=90, put_ask=100, size=0.025)
    broker, snap = hold_short(0.7, crash)
    broker.sync(snap)
    assert broker.liquidate(snap)[0].contracts == pytest.approx(0.02)
    assert broker.liquidate(snap)[0].contracts == pytest.approx(0.02)


def test_liquidation_waits_for_an_offer_and_can_exhaust_the_account():
    broker, snap = hold_short(0.6, strangle(call_bid=30_000, call_ask=0))
    broker.sync(snap)
    assert broker.liquidate(snap) == [] and broker.stats.unquoted == 1
    snap = snapshot(3.0, spot=90_000, package=strangle(call_bid=29_000, call_ask=30_000))
    broker.sync(snap)
    broker.liquidate(snap)
    assert broker.position == 0.0
    assert broker.cash < 0  # the loss beyond the account stays visible


def test_longs_and_rule_free_venues_are_never_liquidated():
    crash = snapshot(2.0, package=strangle(call_bid=1, call_ask=2, put_bid=1, put_ask=2))
    broker = PaperBroker(FREE)
    broker.rebalance(snapshot(1.0), Decision(Side.LONG, 1.0))
    broker.sync(crash)
    assert broker.liquidate(crash) == []
    broker, snap = hold_short(5.0, strangle(call_bid=7_000, call_ask=7_100), rules=None)
    broker.sync(snap)
    assert broker.liquidate(snap) == []


class AlwaysShort:
    name = "always-short"

    def decide(self, snap, context):
        return Decision(Side.SHORT, 1.0)


def test_engine_liquidates_and_cash_reconciles():
    crash = strangle(call_bid=9_000, call_ask=9_100, put_bid=90, put_ask=100)
    snaps = [
        snapshot(1.0),
        snapshot(2.0),
        snapshot(3.0, 68_000, crash),
        snapshot(4.0, 68_000, crash),
    ]
    result = run(snaps, AlwaysShort(), DERIBIT)
    assert [f.reason for f in result.fills] == ["signal", "liquidation", "close"]
    cash = 10_000 - sum(f.contracts * f.price + f.fees for f in result.fills)
    assert result.equity[-1] == pytest.approx(cash)
    assert result.report()["broker"]["liquidations"] == 1
    deribit = backtest([replace(s, venue="deribit") for s in snaps], AlwaysShort())
    assert deribit.report()["config"]["rules"].startswith("DeribitRules(")
    assert deribit.fills == result.fills


def test_missing_mark_falls_back_to_mid():
    call = option(61_000, "C")
    package = Package("call", (Leg(call, replace(quote(call.name, 500, 520), mark=0.0)),))
    assert package_margin(RULES, package, 60_000, short=True, initial=True) == pytest.approx(8_510)
