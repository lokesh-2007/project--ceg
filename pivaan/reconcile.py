"""Settlement reconciliation.

A partner's settlement file lists what it actually credited or failed. This module
compares that file with Pi Vaani's own records and reports every disagreement.
It never moves money. Mismatches are flags for an operator to resolve.

Settlement CSV columns: psp_ref, amount_paise, status, settled_on
  status is CREDITED or FAILED. settled_on is YYYY-MM-DD.
"""
from __future__ import annotations

import csv
import io
import json
import uuid
from dataclasses import asdict, dataclass
from datetime import date, datetime
from typing import Any, Callable

from . import audit
from .db import tx

REQUIRED_COLUMNS = ("psp_ref", "amount_paise", "status", "settled_on")
VALID_STATUS = {"CREDITED", "FAILED"}

MATCHED = "MATCHED"
AMOUNT_MISMATCH = "AMOUNT_MISMATCH"
UNKNOWN_TO_LEDGER = "UNKNOWN_TO_LEDGER"
CREDITED_BUT_OPEN = "CREDITED_BUT_OPEN"
FAILED_BUT_SUCCESS = "FAILED_BUT_SUCCESS"
MISSING_FROM_SETTLEMENT = "MISSING_FROM_SETTLEMENT"

CLOSED_STATES = {"SETTLED", "CLOSED"}
REVERSED_STATES = {"REVERSED", "CLOSED"}


class SettlementFormatError(ValueError):
    pass


@dataclass(frozen=True)
class SettlementRow:
    psp_ref: str
    amount_paise: int
    status: str
    settled_on: date


@dataclass
class Finding:
    category: str
    psp_ref: str
    case_id: str | None
    detail: str


def parse_settlement_csv(text: str) -> list[SettlementRow]:
    reader = csv.DictReader(io.StringIO(text))
    if reader.fieldnames is None or any(c not in reader.fieldnames for c in REQUIRED_COLUMNS):
        raise SettlementFormatError(f"CSV must include columns: {', '.join(REQUIRED_COLUMNS)}")
    rows: list[SettlementRow] = []
    for line_no, raw in enumerate(reader, start=2):
        try:
            status = raw["status"].strip().upper()
            if status not in VALID_STATUS:
                raise ValueError(f"status must be CREDITED or FAILED, got {raw['status']!r}")
            amount = int(raw["amount_paise"])
            if amount <= 0:
                raise ValueError("amount_paise must be positive")
            rows.append(SettlementRow(
                psp_ref=raw["psp_ref"].strip(),
                amount_paise=amount,
                status=status,
                settled_on=date.fromisoformat(raw["settled_on"].strip()),
            ))
        except (ValueError, KeyError, TypeError) as exc:
            raise SettlementFormatError(f"line {line_no}: {exc}") from exc
    return rows


def _ledger(conn: Any) -> dict[str, dict[str, Any]]:
    rows = conn.execute(
        """SELECT p.psp_ref, p.amount_paise, p.merchant_id, c.id AS case_id, c.state
           FROM payments p JOIN cases c ON c.payment_id = p.id""").fetchall()
    return {r["psp_ref"]: dict(r) for r in rows}


def reconcile(conn: Any, rows: list[SettlementRow], *,
              psp_status: Callable[[str], str], actor: str, now: datetime) -> dict[str, Any]:
    ledger = _ledger(conn)
    findings: list[Finding] = []
    counts: dict[str, int] = {}
    seen: set[str] = set()

    for row in rows:
        seen.add(row.psp_ref)
        entry = ledger.get(row.psp_ref)
        if entry is None:
            cat, case_id, detail = UNKNOWN_TO_LEDGER, None, "settlement row has no matching payment"
        elif entry["amount_paise"] != row.amount_paise:
            cat, case_id = AMOUNT_MISMATCH, entry["case_id"]
            detail = f"ledger {entry['amount_paise']} vs settlement {row.amount_paise} paise"
        elif row.status == "CREDITED" and entry["state"] not in CLOSED_STATES:
            cat, case_id = CREDITED_BUT_OPEN, entry["case_id"]
            detail = f"partner credited it but the case is {entry['state']}"
        elif row.status == "FAILED" and entry["state"] in CLOSED_STATES:
            cat, case_id = FAILED_BUT_SUCCESS, entry["case_id"]
            detail = f"partner reports failed but the case is {entry['state']}"
        else:
            cat, case_id, detail = MATCHED, entry["case_id"], "agrees with settlement"
        counts[cat] = counts.get(cat, 0) + 1
        if cat != MATCHED:
            findings.append(Finding(cat, row.psp_ref, case_id, detail))

    # Payments the partner reports as successful but that are absent from the file.
    for psp_ref, entry in ledger.items():
        if psp_ref in seen:
            continue
        if psp_status(psp_ref) == "SUCCESS":
            counts[MISSING_FROM_SETTLEMENT] = counts.get(MISSING_FROM_SETTLEMENT, 0) + 1
            findings.append(Finding(MISSING_FROM_SETTLEMENT, psp_ref, entry["case_id"],
                                    "partner reports success but it is not in this settlement file"))

    run_id = "rec_" + uuid.uuid4().hex[:12]
    report = {
        "run_id": run_id,
        "created_at": now.isoformat(),
        "actor": actor,
        "total_rows": len(rows),
        "counts": counts,
        "findings": [asdict(f) for f in findings],
        "note": "Reconciliation never moves money. Findings need operator review.",
    }
    with tx(conn):
        conn.execute("INSERT INTO reconciliation_runs(id, created_at, actor, total_rows, report_json) "
                     "VALUES (?,?,?,?,?)",
                     (run_id, now.isoformat(), actor, len(rows), json.dumps(report)))
        # Every disagreement becomes a tracked finding that an operator must resolve.
        for f in findings:
            conn.execute(
                """INSERT INTO reconciliation_findings(id, run_id, category, psp_ref, case_id, detail,
                   status, created_at) VALUES (?,?,?,?,?,?,?,?)""",
                ("fnd_" + uuid.uuid4().hex[:12], run_id, f.category, f.psp_ref, f.case_id, f.detail,
                 "OPEN", now.isoformat()))
        audit.append(conn, "reconciliation.run", {
            "run_id": run_id, "total_rows": len(rows), "counts": counts, "actor": actor,
        }, now.isoformat())
    return report


def list_findings(conn: Any, status: str = "OPEN") -> list[dict[str, Any]]:
    rows = conn.execute("SELECT * FROM reconciliation_findings WHERE status=? ORDER BY created_at",
                        (status,)).fetchall()
    return [dict(r) for r in rows]


def resolve_finding(conn: Any, finding_id: str, *, name: str, note: str, now: datetime) -> dict[str, Any]:
    note = note.strip()
    if len(note) < 10:
        raise ValueError("a resolution note of at least 10 characters is required")
    row = conn.execute("SELECT status FROM reconciliation_findings WHERE id=?", (finding_id,)).fetchone()
    if row is None:
        raise KeyError(finding_id)
    if row["status"] != "OPEN":
        raise ValueError("finding is already resolved")
    with tx(conn):
        conn.execute(
            """UPDATE reconciliation_findings SET status='RESOLVED', resolution_note=?,
               resolved_by=?, resolved_at=? WHERE id=? AND status='OPEN'""",
            (note, name, now.isoformat(), finding_id))
        audit.append(conn, "reconciliation.resolved", {"finding_id": finding_id, "by": name},
                     now.isoformat())
    return {"finding_id": finding_id, "status": "RESOLVED"}


def get_run(conn: Any, run_id: str) -> dict[str, Any] | None:
    row = conn.execute("SELECT report_json FROM reconciliation_runs WHERE id=?", (run_id,)).fetchone()
    return json.loads(row["report_json"]) if row else None
