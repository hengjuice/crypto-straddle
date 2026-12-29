import json
from dataclasses import replace

import pytest
from builders import EXPIRY, SAMPLE, Clock, FakeVenue, MovingVenue, quote, snapshot, strangle

from crypto_straddle.data import (
    LiveFeed,
    RecordingSource,
    RecordingWriter,
    StreamStats,
    read_recording,
    stream,
)
from crypto_straddle.products import Strangle


def test_live_feed_builds_snapshots_and_reloads_options_on_a_timer():
    venue, clock = FakeVenue(), Clock()
    feed = LiveFeed(venue, Strangle(), instrument_refresh_seconds=300, clock=clock)
    snap = feed.poll()
    assert (snap.venue, snap.underlying, snap.package.id) == (
        "fake",
        "BTC",
        "strangle:61000-C|59000-P",
    )
    clock.now += 200
    feed.poll()
    assert venue.option_loads == 1
    clock.now += 200
    feed.poll()
    assert venue.option_loads == 2


def test_stream_records_each_snapshot_and_stops_cleanly_after_repeated_errors(tmp_path):
    venue = FakeVenue()
    feed = LiveFeed(venue, Strangle(), clock=Clock())
    ticks = iter(range(1000))
    stats = StreamStats()
    got = []
    with RecordingWriter(tmp_path / "rec.jsonl") as rec:
        for snap in stream(
            feed,
            seconds=100,
            recorder=rec,
            stats=stats,
            max_consecutive_errors=3,
            sleep=lambda s: None,
            clock=lambda: next(ticks),
        ):
            got.append(snap)
            if len(got) == 2:
                venue.fail = True
    assert len(got) == 2
    assert stats.stopped_early and stats.errors == 3
    assert len(list(read_recording(tmp_path / "rec.jsonl"))) == 2


def test_recording_source_merges_files_in_time_order_and_applies_window(tmp_path):
    with RecordingWriter(tmp_path / "a" / "1.jsonl") as rec:
        for t in (1.0, 3.0, 5.0):
            rec.write(snapshot(t))
    with RecordingWriter(tmp_path / "b.jsonl") as rec:
        for t in (2.0, 3.0, 4.0):  # 3.0 overlaps: kept once
            rec.write(snapshot(t))
    source = RecordingSource([tmp_path / "a", tmp_path / "b.jsonl"])
    assert [s.ts for s in source] == [1.0, 2.0, 3.0, 4.0, 5.0]
    assert [s.ts for s in RecordingSource([tmp_path], start=2.0, end=4.0)] == [2.0, 3.0, 4.0]


def test_recording_source_errors_on_missing_paths(tmp_path):
    with pytest.raises(FileNotFoundError):
        list(RecordingSource([tmp_path / "nope.jsonl"]))


def test_real_derive_sample_is_readable_and_sane():
    snaps = list(RecordingSource([SAMPLE]))
    assert len(snaps) > 100
    for s in snaps:
        call, put = s.package.legs
        assert call.instrument.strike > s.spot > put.instrument.strike
        assert s.package.bid < s.package.ask
        assert s.venue == "derive"


def test_live_feed_keeps_quoting_earlier_selections_until_they_expire():
    clock = Clock()
    feed = LiveFeed(MovingVenue([60_000, 62_000]), Strangle(), clock=clock)
    first, second = feed.poll(), feed.poll()
    assert first.quotes == ()
    assert second.package.id == "strangle:63000-C|61000-P"
    held = second.requote(first.package)
    assert held.id == first.package.id
    assert held.bid == 1_100 + 100  # the 61000 call is now 1000 in the money
    clock.now = EXPIRY - 7 * 3600
    assert feed.poll().requote(first.package) is not None
    feed._selected = {name: int(clock.now) for name in feed._selected}  # as if they expired now
    assert feed.poll().requote(first.package) is None


def test_recordings_keep_other_quotes_and_version_2_still_loads(tmp_path):
    path = tmp_path / "mixed.jsonl"
    extra = replace(snapshot(2.0), quotes=(quote("BTC-X-65000-C", 10, 12),))
    with RecordingWriter(path) as rec:
        rec.write(snapshot(1.0))
        rec.write(extra)
    assert [json.loads(line)["v"] for line in path.read_text().splitlines()] == [2, 3]
    assert list(read_recording(path)) == [snapshot(1.0), extra]
    old = next(iter(RecordingSource([SAMPLE])))
    assert old.quotes is None
    assert old.requote(old.package) == old.package
    assert old.requote(strangle()) is None
