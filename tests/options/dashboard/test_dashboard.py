import json
import threading
import urllib.error
import urllib.request

import pytest
from builders import SAMPLE, snapshot

from crypto_straddle.apps import backtest
from crypto_straddle.dashboard import RunStore, make_server
from crypto_straddle.data import RecordingSource
from crypto_straddle.engine import EVENTS_FILE, EventLog, run
from crypto_straddle.strategies import Decision, Side


class AlwaysLong:
    name = "always-long"

    def decide(self, snap, context):
        return Decision(Side.LONG, 0.2)


def read_events(path):
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def test_engine_writes_ticks_fills_and_end(tmp_path):
    path = tmp_path / EVENTS_FILE
    with EventLog(path) as log:
        result = run([snapshot(t) for t in (1.0, 2.0, 3.0)], AlwaysLong(), events=log)
    events = read_events(path)
    kinds = [e["type"] for e in events]
    assert kinds.count("tick") == 3
    assert kinds.count("fill") == len(result.fills) == 2  # entry, then the final close
    assert kinds[-1] == "end"
    assert events[-1]["equity"] == pytest.approx(result.equity[-1])
    first_fill = next(i for i, k in enumerate(kinds) if k == "fill")
    assert kinds[first_fill + 1] == "tick"  # a fill is logged just before the tick it happened on
    tick = next(e for e in events if e["type"] == "tick")
    assert {"bid", "ask", "mid", "iv", "position", "equity", "legs", "decision"} <= tick.keys()


def test_store_summarizes_a_backtest(tmp_path):
    out = tmp_path / "runs" / "bt1"
    result = backtest(RecordingSource([SAMPLE]), AlwaysLong(), events_path=out / EVENTS_FILE)
    store = RunStore(tmp_path / "runs")
    [summary] = store.list_runs()
    assert (
        summary["name"] == "bt1"
        and summary["status"] == "finished"
        and summary["mode"] == "backtest"
    )
    assert summary["ticks"] == len(result.times)
    assert summary["trades"] == len(result.fills)
    assert summary["pnl"] == pytest.approx(result.metrics["pnl"])
    assert summary["fees"] == pytest.approx(result.fees_paid)


def test_store_reads_incrementally_and_ignores_partial_lines(tmp_path):
    folder = tmp_path / "live1"
    folder.mkdir()
    path = folder / EVENTS_FILE
    path.write_text(
        '{"type": "start", "ts": 1, "capital": 100}\n{"type": "tick", "ts": 2, "equity": 1'
    )  # tick half written
    store = RunStore(tmp_path)
    first = store.read_events("live1", 0)
    assert [e["type"] for e in first["events"]] == ["start"]
    assert first["status"] == "live"  # just modified, no end event
    with path.open("a") as fh:
        fh.write('01, "position": 0}\n')
    second = store.read_events("live1", first["next"])
    assert second["events"][0]["equity"] == 101
    assert second["summary"]["pnl"] == pytest.approx(1)


def test_store_rejects_paths_outside_the_runs_folder(tmp_path):
    (tmp_path / "runs").mkdir()
    (tmp_path / "secret").mkdir()
    (tmp_path / "secret" / EVENTS_FILE).write_text("{}\n")
    store = RunStore(tmp_path / "runs")
    for name in ("../secret", "..", "", "a/b", "..\\secret"):
        assert store.read_events(name) is None


@pytest.fixture
def server(tmp_path):
    out = tmp_path / "bt1"
    backtest(RecordingSource([SAMPLE]), AlwaysLong(), events_path=out / EVENTS_FILE)
    srv = make_server(tmp_path, port=0)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()
    srv.server_close()


def get(url):
    with urllib.request.urlopen(url, timeout=5) as resp:
        return resp.status, resp.headers.get("Content-Type"), resp.read()


def test_server_serves_page_runs_and_events(server):
    status, ctype, body = get(server + "/")
    assert status == 200 and "text/html" in ctype and b"crypto-straddle" in body
    status, ctype, body = get(server + "/static/app.js")
    assert status == 200 and b"uPlot" in body
    runs = json.loads(get(server + "/api/runs")[2])["runs"]
    assert [r["name"] for r in runs] == ["bt1"]
    page = json.loads(get(server + "/api/runs/bt1/events?offset=0")[2])
    assert page["events"][0]["type"] == "start" and page["status"] == "finished"
    rest = json.loads(get(server + f"/api/runs/bt1/events?offset={page['next']}")[2])
    assert rest["events"] == []


@pytest.mark.parametrize("path", ["/api/runs/nope/events", "/static/../server.py", "/api/other"])
def test_server_404s(server, path):
    with pytest.raises(urllib.error.HTTPError) as err:
        get(server + path)
    assert err.value.code == 404
