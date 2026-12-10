"""API keys and roles.

Keys are shown once at creation and stored only as SHA-256 hashes.
Roles:
  merchant - sees and creates payments for its own merchant_id only
  ops      - sees all cases, approves flagged actions, runs sweeps and audit checks
"""
from __future__ import annotations

import hashlib
import secrets
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone

ROLES = {"merchant", "ops"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS api_keys (
    key_hash     TEXT PRIMARY KEY,
    name         TEXT NOT NULL,
    role         TEXT NOT NULL CHECK (role IN ('merchant', 'ops')),
    merchant_id  TEXT,
    created_at   TEXT NOT NULL,
    revoked_at   TEXT
);
"""


@dataclass(frozen=True)
class Principal:
    name: str
    role: str
    merchant_id: str | None
    id: str = ""          # stable identifier derived from the key hash, used for two-person rules


def _hash(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def create_key(conn: sqlite3.Connection, *, name: str, role: str,
               merchant_id: str | None = None) -> str:
    if role not in ROLES:
        raise ValueError(f"role must be one of {sorted(ROLES)}")
    if role == "merchant" and not merchant_id:
        raise ValueError("merchant keys need a merchant_id")
    key = "pvk_" + secrets.token_urlsafe(24)
    conn.execute(
        "INSERT INTO api_keys(key_hash, name, role, merchant_id, created_at) VALUES (?,?,?,?,?)",
        (_hash(key), name, role, merchant_id if role == "merchant" else None,
         datetime.now(timezone.utc).isoformat()))
    return key


def lookup(conn: sqlite3.Connection, key: str) -> Principal | None:
    row = conn.execute(
        "SELECT name, role, merchant_id FROM api_keys WHERE key_hash=? AND revoked_at IS NULL",
        (_hash(key),)).fetchone()
    if row is None:
        return None
    return Principal(name=row["name"], role=row["role"], merchant_id=row["merchant_id"],
                     id=_hash(key)[:16])


def revoke_key(conn: sqlite3.Connection, key: str) -> bool:
    cur = conn.execute("UPDATE api_keys SET revoked_at=? WHERE key_hash=? AND revoked_at IS NULL",
                       (datetime.now(timezone.utc).isoformat(), _hash(key)))
    return cur.rowcount > 0
