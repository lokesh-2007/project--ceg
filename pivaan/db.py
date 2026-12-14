"""Database access for SQLite (development and tests) and PostgreSQL (production).

Both engines expose the same tiny surface used by the rest of the code:
  execute(sql, params)  with '?' placeholders (converted for PostgreSQL)
  begin() / commit() / rollback()
Rows support row["column"] and dict(row).
"""
from __future__ import annotations

import logging
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator

from .migrations import MIGRATIONS, TRACKING

log = logging.getLogger("pivaan.db")


class Database:
    dialect = "base"

    def execute(self, sql: str, params: tuple | list = ()) -> Any:
        raise NotImplementedError

    def begin(self) -> None: self.execute("BEGIN")
    def commit(self) -> None: self.execute("COMMIT")
    def rollback(self) -> None: self.execute("ROLLBACK")
    def close(self) -> None: pass


class SQLiteDatabase(Database):
    dialect = "sqlite"

    def __init__(self, path: str) -> None:
        self._conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        if path != ":memory:":
            self._conn.execute("PRAGMA journal_mode = WAL")

    def execute(self, sql, params=()):
        return self._conn.execute(sql, params)

    def begin(self) -> None:
        self._conn.execute("BEGIN IMMEDIATE")

    def close(self) -> None:
        self._conn.close()


class PostgresDatabase(Database):
    dialect = "postgres"

    def __init__(self, url: str) -> None:
        import psycopg
        from psycopg.rows import dict_row
        self._conn = psycopg.connect(url, autocommit=True, row_factory=dict_row)

    def execute(self, sql, params=()):
        return self._conn.execute(sql.replace("?", "%s"), params)

    def close(self) -> None:
        self._conn.close()


def _apply_migrations(db: Database) -> list[int]:
    db.execute(TRACKING)
    applied = {r["version"] for r in db.execute("SELECT version FROM schema_migrations").fetchall()}
    newly: list[int] = []
    for m in MIGRATIONS:
        if m.version in applied:
            continue
        statements = m.sqlite if db.dialect == "sqlite" else m.postgres
        db.begin()
        try:
            for stmt in statements:
                db.execute(stmt)
            db.execute("INSERT INTO schema_migrations(version, name, applied_at) VALUES (?,?,?)",
                       (m.version, m.name, datetime.now(timezone.utc).isoformat()))
            db.commit()
        except BaseException:
            db.rollback()
            raise
        newly.append(m.version)
        log.info("applied migration %s: %s", m.version, m.name)
    return newly


def connect(url_or_path: str = ":memory:", *, migrate: bool = True) -> Database:
    """Open a database. With migrate=True (default) the schema is brought up to date.

    'postgresql://...' selects PostgreSQL; anything else is a SQLite file path.
    Read-only checks such as preflight pass migrate=False so they never change data.
    """
    if url_or_path.startswith(("postgresql://", "postgres://")):
        db: Database = PostgresDatabase(url_or_path)
    else:
        db = SQLiteDatabase(url_or_path)
    if migrate:
        _apply_migrations(db)
    return db


def current_version(db: Database) -> int:
    row = db.execute("SELECT MAX(version) AS v FROM schema_migrations").fetchone()
    return int(row["v"] or 0)


@contextmanager
def tx(db: Database) -> Iterator[Database]:
    db.begin()
    try:
        yield db
    except BaseException:
        db.rollback()
        raise
    else:
        db.commit()
