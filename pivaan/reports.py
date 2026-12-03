"""Operational reports. Read-only: nothing here changes case or payment state."""
from __future__ import annotations

import csv
import io
from datetime import datetime, timedelta, timezone
from typing import Any

from .clock import Clock

STALE_INTENT_COLUMNS = ["payment_id", "case_id", "merchant_id", "amount_paise", "created_at", "age_minutes"]


def _iso(dt: datetime) -> str:
    # Same format the service writes to the database, so string comparison is correct.
    return dt.astimezone(timezone.utc).isoformat(timespec="microseconds")


def stale_intents(conn: Any, now: datetime, older_than_seconds: int = 900) -> list[dict[str, Any]]:
    """Payments the partner has never confirmed, created more than `older_than_seconds` ago.

    Ops checks each one directly with the partner before voiding it. Oldest first.
    """
    cutoff = _iso(now - timedelta(seconds=older_than_seconds))
    rows = conn.execute(
        """SELECT p.id AS payment_id, p.merchant_id, p.amount_paise, p.created_at, c.id AS case_id
           FROM payments p JOIN cases c ON c.payment_id = p.id
           WHERE p.status = 'INTENT' AND p.created_at < ? ORDER BY p.created_at""",
        (cutoff,)).fetchall()
    out = []
    for r in rows:
        row = dict(r)
        created = datetime.fromisoformat(row["created_at"])
        row["age_minutes"] = int((now - created).total_seconds() // 60)
        out.append(row)
    return out


def to_csv(rows: list[dict[str, Any]]) -> str:
    """CSV for the daily ops export. Payer identity is deliberately absent: the report needs
    only what ops needs to find and check each payment with the partner."""
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=STALE_INTENT_COLUMNS, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow(row)
    return buf.getvalue()


def daily_stale_intent_report(conn: Any, clock: Clock, older_than_seconds: int = 900) -> str:
    return to_csv(stale_intents(conn, clock.now(), older_than_seconds))
