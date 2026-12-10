"""Signed partner webhook intake.

Wire format (the contract we ask every partner adapter to map onto):
  Headers
    X-Pivaan-Timestamp: unix seconds when the partner sent the event
    X-Pivaan-Signature: hex HMAC-SHA256 of  "<timestamp>.<raw body>"  using the shared secret
  Body (JSON)
    {"event_id": "...", "type": "payment.status",
     "data": {"psp_ref": "...", "status": "SUCCESS|FAILED|REVERSED|PENDING"}}

Protections
  * Signature must match, compared in constant time.
  * Timestamp must be within MAX_SKEW_SECONDS of our clock (replay window).
  * event_id is unique. A repeat is acknowledged and ignored, so partner retries are safe.
"""
from __future__ import annotations

import hashlib
import hmac
import json
from dataclasses import dataclass
from typing import Any

MAX_SKEW_SECONDS = 300
VALID_STATUS = {"SUCCESS", "FAILED", "REVERSED", "PENDING"}
TERMINAL_STATUS = {"SUCCESS", "FAILED", "REVERSED"}


class WebhookError(Exception):
    status = 400


class BadSignature(WebhookError):
    status = 401


class StaleTimestamp(WebhookError):
    status = 401


class MalformedEvent(WebhookError):
    status = 422


@dataclass(frozen=True)
class PartnerEvent:
    event_id: str
    psp_ref: str
    status: str


def sign(secret: str, timestamp: int, body: bytes) -> str:
    """Helper for partners and tests: produce the signature header value."""
    message = f"{timestamp}.".encode() + body
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


def verify_and_parse(secret: str, *, timestamp_header: str | None, signature_header: str | None,
                     body: bytes, now_epoch: int) -> PartnerEvent:
    if not timestamp_header or not signature_header:
        raise BadSignature("missing signature headers")
    try:
        ts = int(timestamp_header)
    except ValueError as exc:
        raise BadSignature("timestamp is not an integer") from exc
    expected = sign(secret, ts, body)
    if not hmac.compare_digest(expected, signature_header.strip().lower()):
        raise BadSignature("signature does not match")
    if abs(now_epoch - ts) > MAX_SKEW_SECONDS:
        raise StaleTimestamp("timestamp outside the allowed window")
    try:
        doc: dict[str, Any] = json.loads(body)
        event_id = str(doc["event_id"]).strip()
        data = doc["data"]
        psp_ref = str(data["psp_ref"]).strip()
        status = str(data["status"]).strip().upper()
    except (ValueError, KeyError, TypeError) as exc:
        raise MalformedEvent(f"event is malformed: {exc}") from exc
    if doc.get("type") != "payment.status":
        raise MalformedEvent("unsupported event type")
    if not event_id or len(event_id) > 128 or not psp_ref:
        raise MalformedEvent("event_id and psp_ref are required")
    if status not in VALID_STATUS:
        raise MalformedEvent(f"unknown status {status!r}")
    return PartnerEvent(event_id=event_id, psp_ref=psp_ref, status=status)
