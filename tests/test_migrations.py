from pivaan.db import connect, current_version
from pivaan.migrations import MIGRATIONS


def test_migrations_apply_once_and_are_recorded(database_url):
    db = connect(database_url)
    assert current_version(db) == MIGRATIONS[-1].version
    again = connect(database_url)           # reopening must not re-run anything
    rows = again.execute("SELECT version FROM schema_migrations ORDER BY version").fetchall()
    assert [r["version"] for r in rows] == [m.version for m in MIGRATIONS]


def test_core_tables_exist_on_both_engines(database_url):
    db = connect(database_url)
    for table in ("payments", "cases", "case_events", "decisions", "actions",
                  "complaints", "audit", "outbox", "api_keys", "reconciliation_runs"):
        db.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchall()
