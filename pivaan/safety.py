"""Operational safety: kill switch, daily caps, and state invariants.

The kill switch and caps are read by the decision gates on every evaluation,
so a pause takes effect on the next tick without a deploy.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

import json
from datetime import timedelta as _td

from . import audit
from .db import tx
from .errors import Conflict, Forbidden

log = logging.getLogger("pivaan.safety")

AUTOMATION = "automation_paused"
RESUME_REQUEST = "resume_request"
RESUME_TTL = _td(hours=1)
VALID_STATES = {"PENDING", "STUCK", "SETTLED", "DEBITED_NOT_CREDITED", "AWAITING_REVERSAL",
                "OVERDUE", "ESCALATED", "REVERSED", "CLOSED"}


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="microseconds")


def is_automation_paused(conn: Any) -> bool:
    row = conn.execute("SELECT value FROM controls WHERE name=?", (AUTOMATION,)).fetchone()
    return bool(row and row["value"] == "1")


def set_automation_paused(conn: Any, paused: bool, *, by: str, now: datetime) -> None:
    with tx(conn):
        conn.execute(
            """INSERT INTO controls(name, value, updated_at, updated_by) VALUES (?,?,?,?)
               ON CONFLICT(name) DO UPDATE SET value=excluded.value,
               updated_at=excluded.updated_at, updated_by=excluded.updated_by""",
            (AUTOMATION, "1" if paused else "0", _iso(now), by))
        audit.append(conn, "control.automation", {"paused": paused, "by": by}, _iso(now))


def merchant_reversals_since(conn: Any, merchant_id: str, now: datetime,
                             window: timedelta = timedelta(hours=24)) -> int:
    row = conn.execute(
        """SELECT COUNT(*) AS n FROM actions a
           JOIN cases c ON c.id = a.case_id JOIN payments p ON p.id = c.payment_id
           WHERE p.merchant_id=? AND a.type='REVERSAL' AND a.status='DONE' AND a.updated_at>=?""",
        (merchant_id, _iso(now - window))).fetchone()
    return int(row["n"])


def check_invariants(conn: Any) -> list[dict[str, Any]]:
    """Cheap database-level checks. Each violation means a bug or tampering, not a business event."""
    violations: list[dict[str, Any]] = []

    for r in conn.execute("SELECT id, state FROM cases").fetchall():
        if r["state"] not in VALID_STATES:
            violations.append({"check": "valid_state", "case_id": r["id"], "state": r["state"]})

    for r in conn.execute("SELECT id FROM cases WHERE compensation_paise < 0").fetchall():
        violations.append({"check": "non_negative_compensation", "case_id": r["id"]})

    for r in conn.execute("SELECT id FROM cases WHERE deadline_at < created_at").fetchall():
        violations.append({"check": "deadline_after_creation", "case_id": r["id"]})

    for r in conn.execute(
        """SELECT case_id, COUNT(*) AS n FROM actions
           WHERE type='REVERSAL' AND status='DONE' GROUP BY case_id HAVING COUNT(*) > 1"""
    ).fetchall():
        violations.append({"check": "single_reversal", "case_id": r["case_id"], "count": r["n"]})

    return violations


def report_invariants(conn: Any, now: datetime) -> list[dict[str, Any]]:
    violations = check_invariants(conn)
    if violations:
        log.error("invariant violations detected", extra={"rows": len(violations)})
        with tx(conn):
            audit.append(conn, "invariant.violated", {"violations": violations}, _iso(now))
    return violations


def _control(conn: Any, name: str) -> str | None:
    row = conn.execute("SELECT value FROM controls WHERE name=?", (name,)).fetchone()
    return row["value"] if row and row["value"] else None


def _set_control(conn: Any, name: str, value: str, by: str, now: datetime) -> None:
    conn.execute(
        """INSERT INTO controls(name, value, updated_at, updated_by) VALUES (?,?,?,?)
           ON CONFLICT(name) DO UPDATE SET value=excluded.value,
           updated_at=excluded.updated_at, updated_by=excluded.updated_by""",
        (name, value, _iso(now), by))


def pending_resume(conn: Any, now: datetime) -> dict[str, Any] | None:
    raw = _control(conn, RESUME_REQUEST)
    if not raw:
        return None
    req = json.loads(raw)
    if datetime.fromisoformat(req["at"]) + RESUME_TTL < now:
        return None
    return req


def request_resume(conn: Any, *, principal_id: str, name: str, now: datetime) -> dict[str, Any]:
    """First operator asks to resume automation. Nothing changes until a second operator confirms."""
    if not is_automation_paused(conn):
        raise Conflict("automation is not paused")
    req = {"by": principal_id, "name": name, "at": _iso(now)}
    with tx(conn):
        _set_control(conn, RESUME_REQUEST, json.dumps(req), by=name, now=now)
        audit.append(conn, "control.resume_requested", {"by": name}, _iso(now))
    return req


def confirm_resume(conn: Any, *, principal_id: str, name: str, now: datetime) -> None:
    """Second operator confirms. The same person cannot both request and confirm."""
    req = pending_resume(conn, now)
    if req is None:
        raise Conflict("no pending resume request (requests expire after one hour)")
    if req["by"] == principal_id:
        raise Forbidden("a different operator must confirm the resume")
    with tx(conn):
        _set_control(conn, AUTOMATION, "0", by=name, now=now)
        _set_control(conn, RESUME_REQUEST, "", by=name, now=now)
        audit.append(conn, "control.automation", {"paused": False, "requested_by": req["name"],
                                                  "confirmed_by": name}, _iso(now))
