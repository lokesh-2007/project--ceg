"""Versioned schema migrations for SQLite (development) and PostgreSQL (production).

Rules:
  * Never edit an applied migration. Add a new version instead.
  * Each migration runs in one transaction, and is recorded in schema_migrations.
"""
from __future__ import annotations

from dataclasses import dataclass

TRACKING = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version    INTEGER PRIMARY KEY,
    name       TEXT NOT NULL,
    applied_at TEXT NOT NULL
)
"""


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    sqlite: tuple[str, ...]
    postgres: tuple[str, ...]


V1_SQLITE = (
    """CREATE TABLE payments (
        id TEXT PRIMARY KEY, idem_key TEXT UNIQUE NOT NULL, payer_token TEXT NOT NULL,
        merchant_id TEXT NOT NULL, amount_paise INTEGER NOT NULL CHECK (amount_paise > 0),
        kind TEXT NOT NULL CHECK (kind IN ('P2P','MERCHANT')), psp_ref TEXT NOT NULL,
        created_at TEXT NOT NULL)""",
    "CREATE INDEX ix_payments_payer ON payments(payer_token, created_at)",
    "CREATE INDEX ix_payments_retap ON payments(payer_token, merchant_id, amount_paise, created_at)",
    "CREATE INDEX ix_payments_psp_ref ON payments(psp_ref)",
    """CREATE TABLE cases (
        id TEXT PRIMARY KEY, payment_id TEXT UNIQUE NOT NULL REFERENCES payments(id),
        state TEXT NOT NULL, deadline_at TEXT NOT NULL, created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL, compensation_paise INTEGER NOT NULL DEFAULT 0,
        approved_at TEXT)""",
    "CREATE INDEX ix_cases_state ON cases(state)",
    """CREATE TABLE case_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT, case_id TEXT NOT NULL REFERENCES cases(id),
        from_state TEXT, to_state TEXT NOT NULL, reason TEXT NOT NULL, at TEXT NOT NULL)""",
    """CREATE TABLE decisions (
        id INTEGER PRIMARY KEY AUTOINCREMENT, case_id TEXT NOT NULL REFERENCES cases(id),
        action TEXT NOT NULL, confidence REAL NOT NULL, verdict TEXT NOT NULL,
        gates_json TEXT NOT NULL, policy_version TEXT NOT NULL, at TEXT NOT NULL)""",
    """CREATE TABLE actions (
        key TEXT PRIMARY KEY, case_id TEXT NOT NULL REFERENCES cases(id), type TEXT NOT NULL,
        status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, last_error TEXT,
        updated_at TEXT NOT NULL)""",
    """CREATE TABLE complaints (
        id INTEGER PRIMARY KEY AUTOINCREMENT, case_id TEXT NOT NULL REFERENCES cases(id),
        body TEXT NOT NULL, created_at TEXT NOT NULL)""",
    """CREATE TABLE audit (
        seq INTEGER PRIMARY KEY AUTOINCREMENT, prev_hash TEXT NOT NULL,
        hash TEXT NOT NULL, payload TEXT NOT NULL)""",
    """CREATE TABLE outbox (
        id INTEGER PRIMARY KEY AUTOINCREMENT, topic TEXT NOT NULL, payload TEXT NOT NULL,
        created_at TEXT NOT NULL, published_at TEXT)""",
    """CREATE TABLE api_keys (
        key_hash TEXT PRIMARY KEY, name TEXT NOT NULL,
        role TEXT NOT NULL CHECK (role IN ('merchant','ops')), merchant_id TEXT,
        created_at TEXT NOT NULL, revoked_at TEXT)""",
)

V1_POSTGRES = (
    """CREATE TABLE payments (
        id TEXT PRIMARY KEY, idem_key TEXT UNIQUE NOT NULL, payer_token TEXT NOT NULL,
        merchant_id TEXT NOT NULL, amount_paise BIGINT NOT NULL CHECK (amount_paise > 0),
        kind TEXT NOT NULL CHECK (kind IN ('P2P','MERCHANT')), psp_ref TEXT NOT NULL,
        created_at TEXT NOT NULL)""",
    "CREATE INDEX ix_payments_payer ON payments(payer_token, created_at)",
    "CREATE INDEX ix_payments_retap ON payments(payer_token, merchant_id, amount_paise, created_at)",
    "CREATE INDEX ix_payments_psp_ref ON payments(psp_ref)",
    """CREATE TABLE cases (
        id TEXT PRIMARY KEY, payment_id TEXT UNIQUE NOT NULL REFERENCES payments(id),
        state TEXT NOT NULL, deadline_at TEXT NOT NULL, created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL, compensation_paise BIGINT NOT NULL DEFAULT 0,
        approved_at TEXT)""",
    "CREATE INDEX ix_cases_state ON cases(state)",
    """CREATE TABLE case_events (
        id BIGSERIAL PRIMARY KEY, case_id TEXT NOT NULL REFERENCES cases(id),
        from_state TEXT, to_state TEXT NOT NULL, reason TEXT NOT NULL, at TEXT NOT NULL)""",
    """CREATE TABLE decisions (
        id BIGSERIAL PRIMARY KEY, case_id TEXT NOT NULL REFERENCES cases(id),
        action TEXT NOT NULL, confidence DOUBLE PRECISION NOT NULL, verdict TEXT NOT NULL,
        gates_json TEXT NOT NULL, policy_version TEXT NOT NULL, at TEXT NOT NULL)""",
    """CREATE TABLE actions (
        key TEXT PRIMARY KEY, case_id TEXT NOT NULL REFERENCES cases(id), type TEXT NOT NULL,
        status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, last_error TEXT,
        updated_at TEXT NOT NULL)""",
    """CREATE TABLE complaints (
        id BIGSERIAL PRIMARY KEY, case_id TEXT NOT NULL REFERENCES cases(id),
        body TEXT NOT NULL, created_at TEXT NOT NULL)""",
    """CREATE TABLE audit (
        seq BIGSERIAL PRIMARY KEY, prev_hash TEXT NOT NULL, hash TEXT NOT NULL,
        payload TEXT NOT NULL)""",
    """CREATE TABLE outbox (
        id BIGSERIAL PRIMARY KEY, topic TEXT NOT NULL, payload TEXT NOT NULL,
        created_at TEXT NOT NULL, published_at TEXT)""",
    """CREATE TABLE api_keys (
        key_hash TEXT PRIMARY KEY, name TEXT NOT NULL,
        role TEXT NOT NULL CHECK (role IN ('merchant','ops')), merchant_id TEXT,
        created_at TEXT NOT NULL, revoked_at TEXT)""",
)

V2_SQLITE = (
    """CREATE TABLE reconciliation_runs (
        id TEXT PRIMARY KEY, created_at TEXT NOT NULL, actor TEXT NOT NULL,
        total_rows INTEGER NOT NULL, report_json TEXT NOT NULL)""",
)

V2_POSTGRES = (
    """CREATE TABLE reconciliation_runs (
        id TEXT PRIMARY KEY, created_at TEXT NOT NULL, actor TEXT NOT NULL,
        total_rows BIGINT NOT NULL, report_json TEXT NOT NULL)""",
)

V3_COMMON = (
    "ALTER TABLE cases ADD COLUMN lease_owner TEXT",
    "ALTER TABLE cases ADD COLUMN lease_until TEXT",
    "CREATE INDEX ix_cases_lease ON cases(lease_until)",
)

V3_CONTROLS_SQLITE = (
    """CREATE TABLE controls (
        name TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL,
        updated_by TEXT NOT NULL)""",
)

V3_CONTROLS_POSTGRES = (
    """CREATE TABLE controls (
        name TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL,
        updated_by TEXT NOT NULL)""",
)

V4_COMMON = (
    "ALTER TABLE payments ADD COLUMN status TEXT NOT NULL DEFAULT 'CONFIRMED'",
    "ALTER TABLE payments ADD COLUMN partner_params TEXT",
    "CREATE INDEX ix_payments_status ON payments(status)",
)

V4_BREAKER = (
    """CREATE TABLE partner_circuit (
        name TEXT PRIMARY KEY, state TEXT NOT NULL, failures INTEGER NOT NULL DEFAULT 0,
        opened_at TEXT, probe_until TEXT, updated_at TEXT NOT NULL)""",
)

V5_COMMON = (
    "ALTER TABLE payments ADD COLUMN partner_status TEXT",
    "ALTER TABLE payments ADD COLUMN partner_status_at TEXT",
)

V5_WEBHOOKS = (
    """CREATE TABLE webhook_events (
        event_id TEXT PRIMARY KEY, received_at TEXT NOT NULL, psp_ref TEXT NOT NULL,
        status TEXT NOT NULL, result TEXT NOT NULL)""",
)

V6_COMMON = (
    "ALTER TABLE payments ADD COLUMN request_hash TEXT",
    "ALTER TABLE complaints ADD COLUMN withdrawn_at TEXT",
)

V6_TABLES = (
    """CREATE TABLE compensation_entries (
        id TEXT PRIMARY KEY, case_id TEXT NOT NULL REFERENCES cases(id),
        amount_paise BIGINT NOT NULL CHECK (amount_paise > 0),
        status TEXT NOT NULL CHECK (status IN ('OWED', 'CREDITED')),
        reference TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""",
    """CREATE TABLE reconciliation_findings (
        id TEXT PRIMARY KEY, run_id TEXT NOT NULL, category TEXT NOT NULL,
        psp_ref TEXT NOT NULL, case_id TEXT, detail TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('OPEN', 'RESOLVED')),
        resolution_note TEXT, resolved_by TEXT, resolved_at TEXT, created_at TEXT NOT NULL)""",
)

V7_TABLES = (
    """CREATE TABLE rate_limits (
        bucket TEXT NOT NULL, win BIGINT NOT NULL, count BIGINT NOT NULL,
        PRIMARY KEY (bucket, win))""",
)

V8_COMMON = (
    "ALTER TABLE cases ADD COLUMN outcome TEXT",
)

V9_COMMON = (
    "CREATE INDEX IF NOT EXISTS ix_case_events_case ON case_events(case_id)",
    "CREATE INDEX IF NOT EXISTS ix_decisions_case ON decisions(case_id)",
    "CREATE INDEX IF NOT EXISTS ix_actions_case ON actions(case_id)",
    "CREATE INDEX IF NOT EXISTS ix_complaints_case ON complaints(case_id)",
    "CREATE INDEX IF NOT EXISTS ix_payments_status ON payments(status)",
    "CREATE INDEX IF NOT EXISTS ix_cases_created ON cases(created_at, id)",
    "CREATE INDEX IF NOT EXISTS ix_compensation_status ON compensation_entries(status)",
    "CREATE INDEX IF NOT EXISTS ix_findings_status ON reconciliation_findings(status)",
)
V9_TABLES = (
    """CREATE TABLE audit_checkpoint (
        id INTEGER PRIMARY KEY, seq BIGINT NOT NULL, hash TEXT NOT NULL, verified_at TEXT NOT NULL)""",
)

MIGRATIONS: tuple[Migration, ...] = (
    Migration(1, "core schema, audit, outbox, api keys", V1_SQLITE, V1_POSTGRES),
    Migration(2, "reconciliation runs", V2_SQLITE, V2_POSTGRES),
    Migration(3, "case leases and operational controls",
              V3_COMMON + V3_CONTROLS_SQLITE, V3_COMMON + V3_CONTROLS_POSTGRES),
    Migration(4, "payment intents, shared partner circuit breaker",
              V4_COMMON + V4_BREAKER, V4_COMMON + V4_BREAKER),
    Migration(5, "signed partner webhooks with deduplication",
              V5_COMMON + V5_WEBHOOKS, V5_COMMON + V5_WEBHOOKS),
    Migration(6, "idempotency fingerprints, complaint withdrawal, compensation ledger, findings workflow",
              V6_COMMON + V6_TABLES, V6_COMMON + V6_TABLES),
    Migration(7, "shared rate-limit counters", V7_TABLES, V7_TABLES),
    Migration(8, "record how a case ended, so closed cases keep their outcome",
              V8_COMMON, V8_COMMON),
    Migration(9, "query indexes and audit verification checkpoint",
              V9_COMMON + V9_TABLES, V9_COMMON + V9_TABLES),
)
