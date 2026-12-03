"""Local stub of the reference partner wire format (see http_psp.py). For tests and development only.

Run as a server in a thread, or directly:  python -m pivaan.adapters.stub_partner --port 9099

Behaviour switches (set on the object, or via POST /_stub/faults in tests):
  timeout_next     N   next N requests are held longer than the adapter timeout
  http_500_next    N   next N requests return HTTP 500
  non_json_next    N   next N requests return HTTP 200 with an HTML body (proxy page)
  redirect_next    N   next N requests return HTTP 302
  duplicate_callbacks  whether callbacks are delivered twice
Callbacks are queued in `callbacks`, never sent to Pi Vaani directly, so tests control delivery order.
"""
from __future__ import annotations

import json
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


class StubPartner:
    def __init__(self) -> None:
        self.payments: dict[str, dict[str, Any]] = {}
        self.by_key: dict[str, str] = {}              # Idempotency-Key -> payment_ref
        self.reversal_by_key: dict[str, dict] = {}     # Idempotency-Key -> reply
        self.callbacks: list[dict[str, Any]] = []
        self.timeout_next = 0
        self.http_500_next = 0
        self.non_json_next = 0
        self.redirect_next = 0
        self.hold_seconds = 2.0
        self.lock = threading.Lock()

    # ---- partner behaviour -------------------------------------------------
    def create(self, idem: str | None, body: dict) -> tuple[int, Any]:
        with self.lock:
            if idem and idem in self.by_key:
                ref = self.by_key[idem]
            else:
                ref = "STUB" + uuid.uuid4().hex[:10].upper()
                sim = body.get("sim") or {}
                outcome = sim.get("outcome", "success")
                state = {"success": "COMPLETED", "debited_not_credited": "DEBIT_NO_CREDIT",
                         "pending": "IN_PROGRESS"}.get(outcome, "IN_PROGRESS")
                self.payments[ref] = {"state": state, "reversal_mode": sim.get("reversal_mode", "ok"),
                                      "local_id": body.get("local_id")}
                if idem:
                    self.by_key[idem] = ref
            return 200, {"payment_ref": ref}

    def status(self, ref: str) -> tuple[int, Any]:
        with self.lock:
            p = self.payments.get(ref)
            if p is None:
                return 404, {"error": "unknown payment"}
            return 200, {"state": p["state"]}

    def reverse(self, idem: str | None, ref: str) -> tuple[int, Any]:
        with self.lock:
            if idem and idem in self.reversal_by_key:
                return 200, self.reversal_by_key[idem]
            p = self.payments.get(ref)
            if p is None:
                return 404, {"error": "unknown payment"}
            if p["state"] != "DEBIT_NO_CREDIT":
                return 409, {"error": f"payment is {p['state']}"}
            mode = p["reversal_mode"]
            if mode == "fail":
                return 503, {"error": "reversal unavailable"}
            if mode == "never":
                return 200, {"state": "IN_PROGRESS"}
            p["state"] = "REFUNDED"
            reply = {"state": "REFUNDED"}
            if idem:
                self.reversal_by_key[idem] = reply
            return 200, reply

    # ---- callbacks (what the partner would send to the adapter) ------------
    def queue_callback(self, ref: str, state: str, event_id: str | None = None) -> dict[str, Any]:
        cb = {"id": event_id or "cb_" + uuid.uuid4().hex[:10], "payment_ref": ref, "state": state}
        self.callbacks.append(cb)
        return cb

    def callback_sequence(self) -> list[dict[str, Any]]:
        """Callbacks in delivery order, with duplicates if configured. Tests shuffle this to test ordering."""
        return list(self.callbacks)

    # ---- HTTP server -------------------------------------------------------
    def serve(self, host: str = "127.0.0.1", port: int = 0) -> ThreadingHTTPServer:
        partner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):  # keep test output quiet
                pass

            def _reply(self, code: int, body: Any, raw: bytes | None = None, ctype="application/json"):
                data = raw if raw is not None else json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                if code == 302:
                    self.send_header("Location", "https://example.invalid/elsewhere")
                self.end_headers()
                self.wfile.write(data)

            def _faults(self) -> bool:
                with partner.lock:
                    if partner.timeout_next:
                        partner.timeout_next -= 1
                        hold = True
                    else:
                        hold = False
                    if partner.http_500_next:
                        partner.http_500_next -= 1
                        self._reply(500, {"error": "boom"}); return True
                    if partner.non_json_next:
                        partner.non_json_next -= 1
                        self._reply(200, None, b"<html>proxy</html>", "text/html"); return True
                    if partner.redirect_next:
                        partner.redirect_next -= 1
                        self._reply(302, {}); return True
                if hold:
                    time.sleep(partner.hold_seconds)
                return False

            def _body(self) -> dict:
                n = int(self.headers.get("Content-Length") or 0)
                return json.loads(self.rfile.read(n) or b"{}")

            def do_POST(self):
                if self.path == "/_stub/faults":
                    cfg = self._body()
                    with partner.lock:
                        for k, v in cfg.items():
                            setattr(partner, k, v)
                    return self._reply(200, {"ok": True})
                if self._faults():
                    return
                idem = self.headers.get("Idempotency-Key")
                if self.path == "/v1/payments":
                    code, doc = partner.create(idem, self._body())
                    return self._reply(code, doc)
                if self.path.startswith("/v1/payments/") and self.path.endswith("/reversals"):
                    ref = self.path[len("/v1/payments/"):-len("/reversals")]
                    code, doc = partner.reverse(idem, ref)
                    return self._reply(code, doc)
                self._reply(404, {"error": "no route"})

            def do_GET(self):
                if self._faults():
                    return
                if self.path.startswith("/v1/payments/"):
                    code, doc = partner.status(self.path[len("/v1/payments/"):])
                    return self._reply(code, doc)
                self._reply(404, {"error": "no route"})

        server = ThreadingHTTPServer((host, port), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return server


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=9099)
    args = ap.parse_args()
    srv = StubPartner().serve(port=args.port)
    print(f"stub partner on http://127.0.0.1:{srv.server_address[1]}")
    threading.Event().wait()
