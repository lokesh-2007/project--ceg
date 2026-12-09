"""Scheduled audit anchoring. Run daily from a host that is not the database host.

  PIVAAN_DATABASE_URL=...  PIVAAN_AUDIT_ANCHOR_SECRET=...  python scripts/audit_anchor.py publish /secure/anchors.jsonl
  PIVAAN_DATABASE_URL=...  PIVAAN_AUDIT_ANCHOR_SECRET=...  python scripts/audit_anchor.py check   /secure/anchors.jsonl

`publish` appends one signed anchor. `check` exits 1 if the chain or any earlier anchor no longer matches.
Copy the anchors file to storage the database administrator cannot write to, on the same schedule.
"""
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pivaan import audit_anchor  # noqa: E402
from pivaan.db import connect  # noqa: E402


def main(argv: list[str]) -> int:
    if len(argv) != 3 or argv[1] not in ("publish", "check"):
        print(__doc__)
        return 2
    url = os.environ.get("PIVAAN_DATABASE_URL", "")
    secret = os.environ.get("PIVAAN_AUDIT_ANCHOR_SECRET", "")
    if not url or not secret:
        print("PIVAAN_DATABASE_URL and PIVAAN_AUDIT_ANCHOR_SECRET must be set", file=sys.stderr)
        return 2
    conn = connect(url)
    sink = Path(argv[2])
    if argv[1] == "publish":
        now = datetime.now(timezone.utc).isoformat()
        try:
            record = audit_anchor.publish(conn, secret, sink, now)
        except audit_anchor.AnchorError as exc:
            print(f"publish refused: {exc}", file=sys.stderr)
            return 1
        print(f"anchored {record['checked']} rows")
        return 0
    report = audit_anchor.check(conn, secret, sink)
    print(report)
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
