"""Hash-chained audit log.

Each row stores sha256(prev_hash | payload). Editing or deleting any row breaks
verification from that point on. Limitation: someone who can rewrite the whole
chain can still forge it, so publish the head hash externally (see anchor_head)
to make history rewrites detectable.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from typing import Any

from .logging_setup import redact

GENESIS = "0" * 64


def _digest(prev_hash: str, payload: str) -> str:
    return hashlib.sha256(f"{prev_hash}|{payload}".encode("utf-8")).hexdigest()


def _scrub(value: Any) -> Any:
    """Redact secrets and payer identifiers from every string in the payload before it is stored.

    Audit rows are permanent and hash-chained, so a secret written here can never be removed. Numbers and
    booleans are untouched, so amounts and counts keep their exact values.
    """
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, dict):
        return {k: _scrub(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_scrub(v) for v in value]
    return value


def append(conn: sqlite3.Connection, event_type: str, data: dict[str, Any], at: str) -> str:
    payload = json.dumps({"type": event_type, "at": at, "data": _scrub(data)},
                         sort_keys=True, separators=(",", ":"), default=str)
    row = conn.execute("SELECT hash FROM audit ORDER BY seq DESC LIMIT 1").fetchone()
    prev = row["hash"] if row else GENESIS
    digest = _digest(prev, payload)
    conn.execute("INSERT INTO audit(prev_hash, hash, payload) VALUES (?, ?, ?)",
                 (prev, digest, payload))
    return digest


def verify(conn: sqlite3.Connection) -> dict[str, Any]:
    prev = GENESIS
    checked = 0
    for row in conn.execute("SELECT seq, prev_hash, hash, payload FROM audit ORDER BY seq"):
        if row["prev_hash"] != prev or _digest(prev, row["payload"]) != row["hash"]:
            return {"ok": False, "broken_at_seq": row["seq"], "checked": checked}
        prev = row["hash"]
        checked += 1
    return {"ok": True, "checked": checked, "head": prev}


def anchor_head(conn: sqlite3.Connection) -> str:
    """Return the current head hash. Publish it somewhere independent on a schedule."""
    return verify(conn).get("head", GENESIS)


def sign_head(secret: str, head: str) -> str:
    """HMAC over the chain head, keyed with a secret the database does not hold.

    The chain alone cannot detect someone who rewrites every row and recomputes every hash. A head
    signature taken earlier and stored outside the database can. Keep `secret` out of the database.
    """
    import hmac as _hmac
    return _hmac.new(secret.encode("utf-8"), f"audit-head|{head}".encode("utf-8"), hashlib.sha256).hexdigest()


def verify_head(secret: str, head: str, signature: str) -> bool:
    import hmac as _hmac
    return _hmac.compare_digest(sign_head(secret, head), signature or "")
