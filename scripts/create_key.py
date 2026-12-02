"""Create an API key. The key is printed once and only its hash is stored.

  python scripts/create_key.py --role merchant --merchant chai-07 --name "Chai Stall 07"
  python scripts/create_key.py --role ops --name "Priya (ops)"

Uses the same database as the app (PIVAAN_DATABASE_URL, or PIVAAN_DB, or pivaan.db).
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pivaan import auth  # noqa: E402
from pivaan.config import load_settings  # noqa: E402
from pivaan.db import connect  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--role", required=True, choices=sorted(auth.ROLES))
    parser.add_argument("--merchant", help="required for merchant keys")
    parser.add_argument("--name", required=True)
    parser.add_argument("--db", default=None, help="override the configured database")
    args = parser.parse_args()
    url = args.db or load_settings().database_url
    conn = connect(url)
    key = auth.create_key(conn, name=args.name, role=args.role, merchant_id=args.merchant)
    print(key)
    print("Store this now. It cannot be shown again.", file=sys.stderr)


if __name__ == "__main__":
    main()
