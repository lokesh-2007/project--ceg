"""Daily export of unconfirmed payment intents for ops.

    PIVAAN_DATABASE_URL=postgresql://... python scripts/stale_intents_report.py --out stale.csv

Schedule daily (see docs/RUNBOOK.md, section 11). Read-only. Exit status 0 even when rows are found;
the row count is printed so the scheduler can alert on a non-zero count if it wants to.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pivaan import reports  # noqa: E402
from pivaan.clock import SystemClock  # noqa: E402
from pivaan.db import connect  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default=os.environ.get("PIVAAN_DATABASE_URL", os.environ.get("PIVAAN_DB", "pivaan.db")))
    ap.add_argument("--older-than", type=int, default=900, help="seconds since intent creation (default 900)")
    ap.add_argument("--out", default="-", help="output path, or - for stdout")
    args = ap.parse_args()

    conn = connect(args.db)
    rows = reports.stale_intents(conn, SystemClock().now(), args.older_than)
    text = reports.to_csv(rows)
    if args.out == "-":
        sys.stdout.write(text)
    else:
        Path(args.out).write_text(text, encoding="utf-8")
    print(f"{len(rows)} unconfirmed intents older than {args.older_than}s", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
