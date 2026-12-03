"""HTTP client adapter for a payment partner.

Maps transport and HTTP failures onto the adapter error classes the resilience layer already
understands, so retries and the circuit breaker behave the same for every adapter:

  timeout, connection reset, DNS or refused connection, HTTP 5xx  -> TransientPSPError (retry-safe)
  HTTP 4xx, malformed response, unknown reference                 -> PermanentPSPError

Endpoints (the stub implements these; a real partner's paths and fields go here):
  POST /payments                       {local_id, outcome, reversal_mode} -> {psp_ref}
  GET  /payments/{psp_ref}             -> {status}
  POST /payments/{psp_ref}/reversals   {idempotency_key}                  -> {status}

`outcome` and `reversal_mode` are simulation controls. A production adapter ignores them.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from ..psp import PermanentPSPError, TransientPSPError


class HttpPSPAdapter:
    def __init__(self, base_url: str, *, timeout: float = 2.0, opener: Any = None) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._opener = opener or urllib.request.build_opener()

    # -- PSPAdapter ----------------------------------------------------------------
    def create_payment(self, local_id: str, *, outcome: str = "success",
                       reversal_mode: str = "ok") -> str:
        body = self._call("POST", "/payments",
                          {"local_id": local_id, "outcome": outcome, "reversal_mode": reversal_mode})
        return self._field(body, "psp_ref")

    def get_status(self, psp_ref: str) -> str:
        body = self._call("GET", f"/payments/{urllib.parse.quote(psp_ref, safe='')}")
        return self._field(body, "status")

    def request_reversal(self, idempotency_key: str, psp_ref: str) -> str:
        path = f"/payments/{urllib.parse.quote(psp_ref, safe='')}/reversals"
        body = self._call("POST", path, {"idempotency_key": idempotency_key})
        return self._field(body, "status")

    # -- transport -----------------------------------------------------------------
    def _call(self, method: str, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(self.base_url + path, data=data, method=method,
                                     headers={"Content-Type": "application/json",
                                              "Accept": "application/json"})
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as exc:
            if exc.code >= 500:
                raise TransientPSPError(f"partner HTTP {exc.code} on {method} {path}") from exc
            raise PermanentPSPError(f"partner HTTP {exc.code} on {method} {path}") from exc
        except (TimeoutError, urllib.error.URLError, ConnectionError, OSError) as exc:
            # socket.timeout is TimeoutError on Python 3.10+; reset and refusal are OSError.
            raise TransientPSPError(f"partner unreachable on {method} {path}: {exc}") from exc
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise PermanentPSPError(f"malformed partner response on {method} {path}") from exc
        if not isinstance(parsed, dict):
            raise PermanentPSPError(f"unexpected partner response shape on {method} {path}")
        return parsed

    @staticmethod
    def _field(body: dict[str, Any], name: str) -> str:
        value = body.get(name)
        if not isinstance(value, str) or not value:
            raise PermanentPSPError(f"partner response missing '{name}'")
        return value
