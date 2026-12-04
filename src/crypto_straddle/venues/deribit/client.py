"""Public REST metadata plus a persistent, bounded WebSocket ticker reader."""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable
from typing import Any

import httpx
from websockets.exceptions import WebSocketException
from websockets.sync.client import connect


class DeribitError(RuntimeError):
    """A transport, API, subscription or payload failure."""


class DeribitClient:
    def __init__(
        self,
        base_url: str | None = None,
        *,
        timeout: float = 10.0,
        attempts: int = 3,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        base_url = base_url or os.environ.get(
            "DERIBIT_API_URL", "https://www.deribit.com/api/v2/public"
        )
        self._http = httpx.Client(
            base_url=base_url.rstrip("/") + "/", timeout=timeout, transport=transport
        )
        self._attempts = max(1, attempts)
        self._sleep = sleep

    def call(self, method: str, params: dict[str, Any] | None = None) -> Any:
        if method not in {"get_instruments", "get_index_price"}:
            raise DeribitError(f"unsupported public method: {method}")
        problem = "no attempt made"
        for attempt in range(self._attempts):
            if attempt:
                self._sleep(0.5 * 2 ** (attempt - 1))
            try:
                response = self._http.get(method, params=params)
            except httpx.TransportError as exc:
                problem = str(exc)
                continue
            if response.status_code in {408, 429, 500, 502, 503, 504}:
                problem = f"HTTP {response.status_code}"
                continue
            if response.status_code != 200:
                raise DeribitError(f"{method}: HTTP {response.status_code}")
            try:
                payload = response.json()
            except ValueError as exc:
                raise DeribitError(f"{method}: invalid JSON") from exc
            if not isinstance(payload, dict):
                raise DeribitError(f"{method}: expected a JSON object")
            error = payload.get("error")
            if isinstance(error, dict) and error.get("code") == 10028:
                problem = "API rate limit (10028)"
                continue
            if error:
                raise DeribitError(f"{method}: {error}")
            if "result" not in payload:
                raise DeribitError(f"{method}: response has no result")
            return payload["result"]
        raise DeribitError(f"{method} failed after {self._attempts} attempts ({problem})")

    def close(self) -> None:
        self._http.close()


class TickerStream:
    """One expiry at a time; reconnect on failure or when the selected chain changes.

    The caller repeatedly drains this connection. Initial collection is bounded, and
    stale or missing tickers never become synthetic executable quotes.
    """

    def __init__(
        self,
        url: str | None = None,
        *,
        connect_fn: Callable = connect,
        initial_timeout: float = 5.0,
        poll_timeout: float = 0.25,
        max_age: float = 15.0,
        clock: Callable[[], float] = time.time,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.url = url or os.environ.get("DERIBIT_WS_URL", "wss://www.deribit.com/ws/api/v2")
        self._connect = connect_fn
        self.initial_timeout = initial_timeout
        self.poll_timeout = poll_timeout
        self.max_age = max_age
        self.clock = clock
        self.monotonic = monotonic
        self._socket = None
        self._names: frozenset[str] = frozenset()
        self._ticks: dict[str, dict] = {}
        self._received: dict[str, float] = {}

    def close(self) -> None:
        socket, self._socket = self._socket, None
        self._names = frozenset()
        self._ticks.clear()
        self._received.clear()
        if socket is not None:
            socket.close()

    def quotes(self, names: list[str]) -> dict[str, dict]:
        wanted = frozenset(names)
        if not wanted:
            return {}
        initial = self._socket is None or self._names != wanted
        try:
            if initial:
                self.close()
                self._socket = self._connect(self.url, open_timeout=10, max_size=4 * 1024 * 1024)
                self._names = wanted
                self._socket.send(
                    json.dumps(
                        {
                            "jsonrpc": "2.0",
                            "id": 1,
                            "method": "public/subscribe",
                            "params": {
                                "channels": [f"ticker.{name}.100ms" for name in sorted(wanted)]
                            },
                        }
                    )
                )
            deadline = self.monotonic() + (self.initial_timeout if initial else self.poll_timeout)
            while (remaining := deadline - self.monotonic()) > 0:
                try:
                    message = json.loads(self._socket.recv(timeout=remaining))
                except TimeoutError:
                    break
                if not isinstance(message, dict):
                    raise DeribitError("ticker stream: expected a JSON object")
                if message.get("error"):
                    raise DeribitError(f"ticker subscription: {message['error']}")
                if message.get("method") != "subscription":
                    continue
                params = message.get("params", {})
                raw = params.get("data", {})
                name = raw.get("instrument_name")
                if name not in wanted or params.get("channel") != f"ticker.{name}.100ms":
                    continue
                self._ticks[name] = raw
                self._received[name] = self.clock()
                if initial and wanted <= self._ticks.keys():
                    break
        except (OSError, WebSocketException, ValueError, DeribitError) as exc:
            self.close()
            raise DeribitError(f"ticker stream failed: {exc}") from exc
        now = self.clock()
        fresh = {}
        for name, raw in self._ticks.items():
            try:
                age = now - float(raw["timestamp"]) / 1000
            except (KeyError, TypeError, ValueError):
                continue
            if 0 <= age <= self.max_age and now - self._received[name] <= self.max_age:
                fresh[name] = raw
        return fresh
