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
  * A stored terminal status is never overwritten by a stale or contradictory event
    (see classify_transition). Such events are recorded for review and not applied.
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


APPLY, OUT_OF_ORDER, CONFLICT = "apply", "out_of_order", "conflict"


def classify_transition(current: str | None, incoming: str) -> str:
    """Decide whether an incoming partner status may replace the one we hold.

    Partners retry and deliver events out of order, and each delivery has its own event_id, so
    deduplication alone cannot stop an old event from landing after a newer one.

      apply         first status, same status again, PENDING -> anything, or FAILED -> REVERSED
      out_of_order  an older status arriving late (anything -> PENDING, REVERSED -> FAILED)
      conflict      SUCCESS contradicted by FAILED or REVERSED, or the reverse

    Only "apply" changes the stored status. The other two are stored in webhook_events, audited and
    counted in metrics, so someone can look at them. Both are answered with 200 so the partner does
    not keep retrying an event we have deliberately set aside.
    """
    if current in (None, "PENDING") or incoming == current:
        return APPLY
    if incoming == "PENDING":
        return OUT_OF_ORDER
    if current == "SUCCESS" or incoming == "SUCCESS":
        return CONFLICT
    return APPLY if (current, incoming) == ("FAILED", "REVERSED") else OUT_OF_ORDER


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
