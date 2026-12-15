"""Logical backup and restore check for PostgreSQL.

  python scripts/backup_db.py backup  --url $PIVAAN_DATABASE_URL --out backups/pivaan-<date>.dump
  python scripts/backup_db.py verify  --dump backups/pivaan-<date>.dump --scratch-url postgresql://.../scratch

'verify' restores the dump into a scratch database, checks the schema version and audit chain, and drops nothing
from the source. Run it on a schedule: a backup that has never been restored is not a backup.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlparse, urlunparse

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def _tool(name: str) -> str:
    path = os.environ.get(f"PIVAAN_{name.upper()}_PATH") or shutil.which(name)
    if not path:
        raise SystemExit(f"{name} not found on PATH; set PIVAAN_{name.upper()}_PATH")
    return path


def backup(url: str, out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([_tool("pg_dump"), "--format=custom", "--no-owner", "--no-privileges",
                    f"--file={out}", url], check=True)
    print(f"backup written: {out} ({out.stat().st_size} bytes)")


def verify(dump: Path, scratch_url: str) -> bool:
    from pivaan.db import connect, current_version
    from pivaan.migrations import MIGRATIONS
    from pivaan import audit

    parsed = urlparse(scratch_url)
    admin_url = urlunparse(parsed._replace(path="/postgres"))
    dbname = parsed.path.lstrip("/")
    if not dbname.startswith("scratch"):
        raise SystemExit("scratch database name must start with 'scratch' (safety: never restore over production)")
    import psycopg
    with psycopg.connect(admin_url, autocommit=True) as c:
        c.execute(f'DROP DATABASE IF EXISTS "{dbname}"')
        c.execute(f'CREATE DATABASE "{dbname}"')
    subprocess.run([_tool("pg_restore"), "--no-owner", "--no-privileges", f"--dbname={scratch_url}", str(dump)],
                   check=True)
    db = connect(scratch_url, migrate=False)
    version = current_version(db)
    chain = audit.verify(db)
    ok = version == MIGRATIONS[-1].version and chain["ok"]
    print(f"restored: schema version {version} (expected {MIGRATIONS[-1].version}), "
          f"audit chain {'intact' if chain['ok'] else 'BROKEN'} ({chain.get('checked', 0)} records)")
    db.close()
    return ok


def main() -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("backup")
    b.add_argument("--url", default=os.environ.get("PIVAAN_DATABASE_URL", ""))
    b.add_argument("--out", type=Path, required=True)
    v = sub.add_parser("verify")
    v.add_argument("--dump", type=Path, required=True)
    v.add_argument("--scratch-url", required=True)
    args = parser.parse_args()
    if args.cmd == "backup":
        if not args.url.startswith(("postgresql://", "postgres://")):
            raise SystemExit("backup needs a PostgreSQL URL")
        backup(args.url, args.out)
        return 0
    return 0 if verify(args.dump, args.scratch_url) else 1


if __name__ == "__main__":
    raise SystemExit(main())
