"""Low-level HTTP client for Derive's public (no-account) JSON API.

Docs: https://docs.derive.xyz - every public method is a JSON POST to ``{base}/{method}``.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from typing import Any

import httpx

DEFAULT_BASE_URL = os.environ.get("DERIVE_API_URL", "https://api.derive.xyz/v3/public")
RETRYABLE_STATUS = {408, 425, 429, 500, 502, 503, 504, 520, 521, 522, 524}


class DeriveError(RuntimeError):
    """The API failed, answered with an error, or returned an unexpected shape."""


class DeriveClient:
    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        *,
        timeout: float = 10.0,
        attempts: int = 3,
        backoff: float = 0.5,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._http = httpx.Client(
            base_url=base_url.rstrip("/") + "/", timeout=timeout, transport=transport
        )
        self._attempts = max(1, attempts)
        self._backoff = backoff
        self._sleep = sleep

    def close(self) -> None:
        self._http.close()

    def call(self, method: str, params: dict[str, Any] | None = None) -> Any:
        last_problem = "no attempt made"
        for attempt in range(self._attempts):
            if attempt:
                self._sleep(self._backoff * 2 ** (attempt - 1))
            try:
                response = self._http.post(method, json=params or {})
            except httpx.TransportError as exc:
                last_problem = f"{type(exc).__name__}: {exc}"
                continue
            if response.status_code in RETRYABLE_STATUS:
                last_problem = f"HTTP {response.status_code}"
                continue
            if response.status_code != 200:
                raise DeriveError(f"{method}: HTTP {response.status_code}: {response.text[:200]}")
            payload = response.json()
            if payload.get("error"):
                raise DeriveError(f"{method}: {payload['error']}")
            if "result" not in payload:
                raise DeriveError(f"{method}: response has no result")
            return payload["result"]
        raise DeriveError(f"{method} failed after {self._attempts} attempts ({last_problem})")
