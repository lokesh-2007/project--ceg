"""HTTP partner adapter (reference implementation of the PSPAdapter contract over HTTP).

IMPORTANT: the wire format below is a REFERENCE CONTRACT used with the local stub partner
(`stub_partner.py`). It is not any real partner's API. When a partner is named, copy this class, change
the paths, headers, body shapes and `status_map`, and run `scripts/contract.py` against their sandbox.
Differences belong in the adapter, never in the core contract in `psp.py`.

Reference wire format
  POST /v1/payments                      Idempotency-Key: <local_id>
       {"local_id": "...", "sim": {...}}  ->  {"payment_ref": "..."}
  GET  /v1/payments/{ref}                ->  {"state": "<partner state>"}
  POST /v1/payments/{ref}/reversals      Idempotency-Key: <key>   ->  {"state": "<partner state>"}
  Authorization: Bearer <api key> on every call.

Error classification (this is the part that matters for retries)
  transient  timeout, connection failure or reset, HTTP 408/425/429 and 5xx, a 2xx body that is not JSON
             (usually a proxy page). Safe to retry because create and reversal carry idempotency keys.
  permanent  any other HTTP 4xx, any 3xx (redirects are not followed), a JSON body with the wrong shape,
             and a partner state that has no mapping. The adapter refuses to guess a status.
"""
from __future__ import annotations

import http.client
import ipaddress
import json
import socket
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from ..psp import FAILED, PENDING, REVERSED, SUCCESS, PermanentPSPError, TransientPSPError

# Partner state -> Pi Vaani status. Replace for a real partner. Anything missing is refused.
DEFAULT_STATUS_MAP: dict[str, str] = {
    "IN_PROGRESS": PENDING,
    "COMPLETED": SUCCESS,
    "DEBIT_NO_CREDIT": FAILED,
    "REFUNDED": REVERSED,
}
TRANSIENT_HTTP = {408, 425, 429}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # noqa: D401 - urllib hook
        return None


MAX_REPLY_BYTES = 64 * 1024
# Addresses a partner URL must never point at: cloud metadata and link-local space. Loopback and private
# ranges are allowed only when the adapter is built with allow_private=True (local stub and tests).
_METADATA_HOSTS = {"169.254.169.254", "metadata.google.internal", "100.100.100.200"}


def check_partner_url(base_url: str, *, allow_private: bool) -> None:
    """Reject partner URLs that could be used for server-side request forgery.

    Refuses embedded credentials, metadata endpoints, and link-local addresses always. Refuses loopback
    and private ranges unless allow_private is set. Hostnames are not resolved here; DNS pointing at a
    private address is a deployment control (egress policy), noted in SAFETY.md.
    """
    parsed = urllib.parse.urlparse(base_url)
    if parsed.username or parsed.password:
        raise ValueError("partner url must not contain credentials")
    host = (parsed.hostname or "").lower()
    if not host:
        raise ValueError("partner url has no host")
    if host in _METADATA_HOSTS:
        raise ValueError("partner url points at a metadata endpoint")
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return                                  # a hostname; resolution is an egress-policy concern
    if addr.is_link_local or addr.is_unspecified or addr.is_multicast:
        raise ValueError("partner url points at a link-local or reserved address")
    if (addr.is_loopback or addr.is_private) and not allow_private:
        raise ValueError("partner url points at a loopback or private address")


class UnmappableEvent(ValueError):
    """A partner callback that cannot be translated. Do not forward it; log it and alert."""


def translate_callback(payload: dict[str, Any], status_map: dict[str, str] | None = None) -> dict[str, Any]:
    """Partner callback -> the body Pi Vaani's webhook endpoint expects (docs/WEBHOOKS.md).

    Partner shape (reference): {"id": "...", "payment_ref": "...", "state": "COMPLETED"}.
    Raises UnmappableEvent instead of guessing.
    """
    status_map = status_map or DEFAULT_STATUS_MAP
    try:
        event_id = str(payload["id"]).strip()
        ref = str(payload["payment_ref"]).strip()
        state = str(payload["state"]).strip()
    except (KeyError, TypeError) as exc:
        raise UnmappableEvent(f"callback is missing a field: {exc}") from exc
    if not event_id or not ref:
        raise UnmappableEvent("callback has an empty id or payment_ref")
    if state not in status_map:
        raise UnmappableEvent(f"unmapped partner state {state!r}")
    return {"event_id": event_id, "type": "payment.status",
            "data": {"psp_ref": ref, "status": status_map[state]}}


class HTTPPartnerAdapter:
    def __init__(self, base_url: str, *, api_key: str = "", timeout: float = 5.0,
                 status_map: dict[str, str] | None = None, send_simulator_hints: bool = False,
                 allow_private: bool = False) -> None:
        parsed = urllib.parse.urlparse(base_url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError(f"partner url must be http(s)://host[:port], got {base_url!r}")
        check_partner_url(base_url, allow_private=allow_private)
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout
        self.status_map = dict(status_map or DEFAULT_STATUS_MAP)
        # Only for the stub and the simulator-style sandboxes. A real partner never receives these.
        self.send_simulator_hints = send_simulator_hints
        self._opener = urllib.request.build_opener(_NoRedirect)

    # ------------------------------------------------------------------ PSPAdapter
    def create_payment(self, local_id: str, *, outcome: str = "success", reversal_mode: str = "ok") -> str:
        body: dict[str, Any] = {"local_id": local_id}
        if self.send_simulator_hints:
            body["sim"] = {"outcome": outcome, "reversal_mode": reversal_mode}
        doc = self._call("POST", "/v1/payments", body, idempotency_key=local_id)
        return self._field(doc, "payment_ref")

    def get_status(self, psp_ref: str) -> str:
        doc = self._call("GET", f"/v1/payments/{urllib.parse.quote(psp_ref, safe='')}")
        return self._map(self._field(doc, "state"))

    def request_reversal(self, idempotency_key: str, psp_ref: str) -> str:
        doc = self._call("POST", f"/v1/payments/{urllib.parse.quote(psp_ref, safe='')}/reversals",
                         {}, idempotency_key=idempotency_key)
        return self._map(self._field(doc, "state"))

    # ------------------------------------------------------------------ internals
    def _map(self, state: str) -> str:
        if state not in self.status_map:
            raise PermanentPSPError(f"partner returned unmapped state {state!r}")
        return self.status_map[state]

    @staticmethod
    def _field(doc: Any, name: str) -> str:
        if not isinstance(doc, dict) or not isinstance(doc.get(name), str) or not doc[name]:
            raise PermanentPSPError(f"partner response is missing {name!r}")
        return doc[name]

    def _call(self, method: str, path: str, body: dict | None = None, *,
              idempotency_key: str | None = None) -> Any:
        headers = {"Accept": "application/json"}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        req = urllib.request.Request(self.base_url + path, data=data, method=method, headers=headers)
        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                raw = resp.read(MAX_REPLY_BYTES + 1)
            if len(raw) > MAX_REPLY_BYTES:
                raise PermanentPSPError("partner reply exceeds the size limit")
        except urllib.error.HTTPError as exc:
            exc.close()
            if exc.code in TRANSIENT_HTTP or exc.code >= 500:
                raise TransientPSPError(f"partner returned HTTP {exc.code}") from exc
            raise PermanentPSPError(f"partner rejected the request with HTTP {exc.code}") from exc
        except (socket.timeout, TimeoutError) as exc:
            raise TransientPSPError("partner call timed out") from exc
        except (urllib.error.URLError, ConnectionError, http.client.HTTPException, OSError) as exc:
            raise TransientPSPError(f"partner unreachable: {type(exc).__name__}") from exc
        try:
            return json.loads(raw)
        except ValueError as exc:
            raise TransientPSPError("partner reply was not JSON") from exc
