"""Preflight checks. Run before every production deployment. Exit status 1 if anything fails.

  PIVAAN_ENV=production ... python scripts/preflight.py
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pivaan.config import ConfigError, load_settings  # noqa: E402
from pivaan.db import connect, current_version  # noqa: E402
from pivaan.migrations import MIGRATIONS  # noqa: E402


def check(name, fn):
    try:
        detail = fn()
        print(f"PASS  {name}" + (f"  ({detail})" if detail else ""))
        return True
    except Exception as exc:
        print(f"FAIL  {name}  {exc}")
        return False


def main() -> int:
    results = []
    settings = {}

    def config():
        s = load_settings()
        settings["s"] = s
        if not s.is_production:
            raise ConfigError("PIVAAN_ENV is not 'production'; preflight is for production only")
        return f"environment={s.env}, clock={s.clock}, retention={s.retention_days}d"
    results.append(check("configuration valid for production", config))

    def database():
        s = settings["s"]
        db = connect(s.database_url, migrate=False)
        return f"migrations at version {current_version(db)} of {MIGRATIONS[-1].version}"
    if "s" in settings:
        results.append(check("database reachable and migrated", database))

    def version_current():
        s = settings["s"]
        db = connect(s.database_url, migrate=False)
        if current_version(db) != MIGRATIONS[-1].version:
            raise RuntimeError("database is behind the code; migrations did not apply")
        return None
    if "s" in settings:
        results.append(check("schema is at the latest version", version_current))

    def secrets_present():
        s = settings["s"]
        for name, value in [("token secret", s.token_secret), ("webhook secret", s.webhook_secret)]:
            if len(value) < 32:
                raise RuntimeError(f"{name} too short")
        return None
    if "s" in settings:
        results.append(check("secrets meet length rules", secrets_present))

    def adapter():
        if os.environ.get("PIVAAN_PARTNER_ADAPTER", "") in ("", "none"):
            raise RuntimeError("no partner adapter configured (PIVAAN_PARTNER_ADAPTER)")
        return os.environ["PIVAAN_PARTNER_ADAPTER"]
    results.append(check("partner adapter selected", adapter))

    def legal():
        if os.environ.get("PIVAAN_LEGAL_SIGNOFF", "") != "approved":
            raise RuntimeError("legal sign-off not recorded (set PIVAAN_LEGAL_SIGNOFF=approved after review)")
        return None
    results.append(check("legal sign-off recorded", legal))

    def retention():
        s = settings.get("s")
        if s is None or os.environ.get("PIVAAN_RETENTION_CONFIRMED", "") != "yes":
            raise RuntimeError("retention period not confirmed by compliance (PIVAAN_RETENTION_CONFIRMED=yes)")
        return None
    results.append(check("retention period confirmed", retention))

    failed = results.count(False)
    print(f"\n{len(results) - failed}/{len(results)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
