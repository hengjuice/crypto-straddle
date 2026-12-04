"""A small local web server for the dashboard. Standard library only.

Routes:
    GET /                         the dashboard page
    GET /static/<file>            its CSS and JavaScript
    GET /api/runs                 summary of every run folder
    GET /api/runs/<name>/events   events from ``?offset=`` on, plus the next offset
"""

from __future__ import annotations

import json
import logging
import mimetypes
import threading
import webbrowser
from functools import partial
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from crypto_straddle.dashboard.store import RunStore

STATIC = Path(__file__).parent / "static"
log = logging.getLogger(__name__)


class DashboardHandler(BaseHTTPRequestHandler):
    def __init__(self, *args: Any, store: RunStore, **kwargs: Any) -> None:
        self.store = store
        super().__init__(*args, **kwargs)

    def do_GET(self) -> None:  # noqa: N802 (http.server naming)
        url = urlparse(self.path)
        parts = [unquote(p) for p in url.path.strip("/").split("/") if p]
        try:
            if not parts:
                self._send_file(STATIC / "index.html")
            elif parts[0] == "static" and len(parts) == 2:
                self._send_file(STATIC / parts[1])
            elif parts == ["api", "runs"]:
                self._send_json({"runs": self.store.list_runs()})
            elif len(parts) == 4 and parts[:2] == ["api", "runs"] and parts[3] == "events":
                offset = int(parse_qs(url.query).get("offset", ["0"])[0])
                payload = self.store.read_events(parts[2], max(0, offset))
                if payload is None:
                    self._send_json({"error": "unknown run"}, HTTPStatus.NOT_FOUND)
                else:
                    self._send_json(payload)
            else:
                self._send_json({"error": "not found"}, HTTPStatus.NOT_FOUND)
        except ValueError:
            self._send_json({"error": "bad request"}, HTTPStatus.BAD_REQUEST)

    def _send_file(self, path: Path) -> None:
        path = path.resolve()
        if path.parent != STATIC.resolve() or not path.is_file():
            self._send_json({"error": "not found"}, HTTPStatus.NOT_FOUND)
            return
        body = path.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header(
            "Content-Type",
            (mimetypes.guess_type(path.name)[0] or "application/octet-stream") + "; charset=utf-8",
        )
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, payload: Any, status: HTTPStatus = HTTPStatus.OK) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:  # quiet by default
        log.debug("%s - %s", self.address_string(), format % args)


def make_server(runs_dir: Path, host: str = "127.0.0.1", port: int = 8050) -> ThreadingHTTPServer:
    store = RunStore(runs_dir)
    return ThreadingHTTPServer((host, port), partial(DashboardHandler, store=store))


def serve(
    runs_dir: Path, host: str = "127.0.0.1", port: int = 8050, open_browser: bool = True
) -> None:
    server = make_server(runs_dir, host, port)
    url = f"http://{host}:{server.server_address[1]}/"
    print(f"dashboard: {url}  (watching {runs_dir.resolve()}; Ctrl+C to stop)")
    if open_browser:
        threading.Timer(0.5, webbrowser.open, args=(url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
