"""Local HTTP stub of a payment partner, for testing the HTTP adapter without a sandbox.

It wraps SimulatedPSP, so its business rules (idempotent create, reversal idempotency, the
reversal modes ok / fail / never) are exactly the simulator's. What it adds is transport
misbehaviour a real partner can show:

  delay_seconds        every response waits this long   -> client timeouts
  lose_next_creates    the next N creates are processed, then the connection is dropped
                       without a reply                 -> the create happened, the caller doesn't know
  fail_next            the next N requests get HTTP 503 -> transient outage

Callbacks: `emit()` records partner status events in the order they were produced. Tests
deliver them to the service in any order (for example reversed) to check out-of-order handling.

Stdlib only. Bind to 127.0.0.1 and use an ephemeral port.
"""
from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from ..psp import PermanentPSPError, SimulatedPSP, TransientPSPError


@dataclass
class Callback:
    event_id: str
    psp_ref: str
    status: str


@dataclass
class StubPartner:
    delay_seconds: float = 0.0
    lose_next_creates: int = 0
    fail_next: int = 0
    psp: SimulatedPSP = field(default_factory=SimulatedPSP)
    callbacks: list[Callback] = field(default_factory=list)
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _server: ThreadingHTTPServer | None = None
    _thread: threading.Thread | None = None

    # -- lifecycle -----------------------------------------------------------------
    def start(self) -> str:
        partner = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args: Any) -> None:    # keep test output quiet
                pass

            def _send(self, code: int, payload: dict[str, Any]) -> None:
                data = json.dumps(payload).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _body(self) -> dict[str, Any]:
                n = int(self.headers.get("Content-Length") or 0)
                return json.loads(self.rfile.read(n).decode("utf-8") or "{}")

            def _dispatch(self, method: str) -> None:
                partner._pause()
                if partner._take("fail_next"):
                    self._send(503, {"error": "partner unavailable"})
                    return
                try:
                    code, payload, drop = partner._route(method, self.path,
                                                         self._body() if method == "POST" else {})
                except TransientPSPError as exc:
                    self._send(503, {"error": str(exc)})
                    return
                except PermanentPSPError as exc:
                    self._send(404 if "unknown psp reference" in str(exc) else 422, {"error": str(exc)})
                    return
                except ValueError as exc:
                    self._send(400, {"error": str(exc)})
                    return
                if drop:
                    self.close_connection = True       # processed, but no reply reaches the caller
                    return
                self._send(code, payload)

            def do_GET(self) -> None:
                self._dispatch("GET")

            def do_POST(self) -> None:
                self._dispatch("POST")

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}"

    def stop(self) -> None:
        if self._server:
            self._server.shutdown()
            self._server.server_close()
            self._server = None

    def __enter__(self) -> "StubPartner":
        self.start()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.stop()

    # -- controls ------------------------------------------------------------------
    def emit(self, event_id: str, psp_ref: str, status: str) -> None:
        with self._lock:
            self.callbacks.append(Callback(event_id, psp_ref, status))

    # -- internals -----------------------------------------------------------------
    def _pause(self) -> None:
        if self.delay_seconds:
            time.sleep(self.delay_seconds)

    def _take(self, counter: str) -> bool:
        with self._lock:
            n = getattr(self, counter)
            if n > 0:
                setattr(self, counter, n - 1)
                return True
            return False

    def _route(self, method: str, path: str, body: dict[str, Any]) -> tuple[int, dict[str, Any], bool]:
        parts = [p for p in path.split("?")[0].split("/") if p]
        if method == "POST" and parts == ["payments"]:
            local_id = body.get("local_id")
            if not isinstance(local_id, str) or not local_id:
                raise ValueError("local_id is required")
            ref = self.psp.create_payment(local_id, outcome=body.get("outcome", "success"),
                                          reversal_mode=body.get("reversal_mode", "ok"))
            drop = self._take("lose_next_creates")
            return 200, {"psp_ref": ref}, drop
        if method == "GET" and len(parts) == 2 and parts[0] == "payments":
            return 200, {"status": self.psp.get_status(parts[1])}, False
        if method == "POST" and len(parts) == 3 and parts[0] == "payments" and parts[2] == "reversals":
            key = body.get("idempotency_key")
            if not isinstance(key, str) or not key:
                raise ValueError("idempotency_key is required")
            return 200, {"status": self.psp.request_reversal(key, parts[1])}, False
        raise ValueError(f"no route for {method} {path}")
