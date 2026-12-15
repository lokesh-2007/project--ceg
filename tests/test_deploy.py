"""Deployment-readiness checks: backup restores, lock file is complete, templates have no working secrets."""
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _pg_bin():
    try:
        import pgserver
    except ImportError:
        return None
    path = Path(pgserver.__file__).parent / "pginstall" / "bin"
    return path if (path / "pg_dump").exists() else None


def test_backup_restores_into_scratch_and_verifies(tmp_path, pg_url):
    bindir = _pg_bin()
    if bindir is None:
        pytest.skip("PostgreSQL client tools not available")
    import psycopg
    from pivaan.db import connect
    from tests.conftest import _reset_postgres
    from tests.conftest import make_payment
    from pivaan.service import PivaanService
    from pivaan.clock import ManualClock
    from pivaan.psp import SimulatedPSP

    _reset_postgres(pg_url)
    svc = PivaanService(connect(pg_url), SimulatedPSP(), ManualClock(), gateway_sleep=lambda _s: None)
    make_payment(svc, n=1200, outcome="success")
    scratch = pg_url.replace("/postgres?", "/scratch_test?")
    with psycopg.connect(pg_url, autocommit=True) as admin:          # pg_url already points at the admin database
        admin.execute("DROP DATABASE IF EXISTS scratch_test")
        admin.execute("CREATE DATABASE scratch_test")
    env = dict(os.environ, PIVAAN_PG_DUMP_PATH=str(bindir / "pg_dump"),
               PIVAAN_PG_RESTORE_PATH=str(bindir / "pg_restore"))
    dump = tmp_path / "t.dump"
    backup = subprocess.run([sys.executable, str(ROOT / "scripts" / "backup_db.py"), "backup",
                             "--url", pg_url, "--out", str(dump)], env=env, capture_output=True, text=True)
    assert backup.returncode == 0, backup.stderr
    verify = subprocess.run([sys.executable, str(ROOT / "scripts" / "backup_db.py"), "verify",
                             "--dump", str(dump), "--scratch-url", scratch], env=env,
                            capture_output=True, text=True)
    assert verify.returncode == 0, verify.stdout + verify.stderr
    assert "audit chain intact" in verify.stdout


def test_verify_refuses_to_restore_over_a_non_scratch_database(tmp_path):
    result = subprocess.run([sys.executable, str(ROOT / "scripts" / "backup_db.py"), "verify",
                             "--dump", str(tmp_path / "x.dump"),
                             "--scratch-url", "postgresql://u:p@localhost/pivaan"],
                            capture_output=True, text=True)
    assert result.returncode != 0 and "scratch" in (result.stdout + result.stderr)


def test_lock_file_pins_every_runtime_requirement():
    lock = (ROOT / "requirements.lock").read_text()
    pins = dict(re.findall(r"^([a-z0-9_.\-\[\]]+)==(\S+)$", lock, re.M))
    for pkg in ["fastapi", "uvicorn", "pydantic", "psycopg-binary"]:
        assert pkg in pins, pkg


def test_templates_contain_no_working_secrets_and_name_their_blockers():
    for name in ["env.staging.example", "env.production.example"]:
        text = (ROOT / "deploy" / name).read_text()
        assert "CHANGE_ME" in text
        assert "dev-only-change-me" not in text
    prod = (ROOT / "deploy" / "env.production.example").read_text()
    assert "BLOCKER" in prod and "PIVAAN_SIMULATOR=0" in prod


def test_image_runs_as_non_root_and_bakes_in_no_secrets():
    dockerfile = (ROOT / "Dockerfile").read_text()
    assert "USER 10001" in dockerfile
    assert "PIVAAN_TOKEN_SECRET=" not in dockerfile and "PIVAAN_WEBHOOK_SECRET=" not in dockerfile
    assert "requirements.lock" in dockerfile
