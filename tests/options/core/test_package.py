import json
from dataclasses import replace

import pytest
from builders import option, quote, snapshot, strangle

from crypto_straddle.core import Leg, Package, Snapshot


def test_long_only_package_prices_sum_leg_bids_and_asks():
    p = strangle()  # call 500/520, put 480/500
    assert (p.bid, p.ask) == (980, 1020)
    assert p.mid == 1000
    assert p.spread_pct == pytest.approx(0.04)
    assert p.iv == pytest.approx(0.6)
    assert p.delta == pytest.approx(0.0)
    assert p.id == "strangle:BTC-X-61000-C|BTC-X-59000-P"


def test_spread_with_a_short_leg_prices_and_sizes_correctly():
    long_call, short_call = option(60_000, "C"), option(62_000, "C")
    spread = Package(
        "call-spread",
        (
            Leg(long_call, quote(long_call.name, 900, 950, size=4)),
            Leg(
                short_call,
                replace(quote(short_call.name, 400, 420), bid_size=1, ask_size=10),
                ratio=-1,
            ),
        ),
    )
    assert spread.ask == 950 - 400  # buy the long leg at its ask, sell the short leg at its bid
    assert spread.bid == 900 - 420
    assert spread.available(buying=True) == 1  # limited by the short leg's bid size
    assert spread.available(buying=False) == 4
    assert "-1x" in spread.id


def test_snapshot_round_trips_through_json():
    snap = snapshot(5.0)
    assert Snapshot.from_record(json.loads(json.dumps(snap.to_record()))) == snap


def test_snapshot_rejects_unknown_record_version():
    record = snapshot(5.0).to_record()
    record["v"] = 1
    with pytest.raises(ValueError, match="version"):
        Snapshot.from_record(record)


def test_hours_to_expiry():
    snap = snapshot(0.0, package=strangle(expiry=7200))
    assert snap.hours_to_expiry == 2.0
