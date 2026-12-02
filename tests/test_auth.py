import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402

from pivaan import auth  # noqa: E402
from pivaan.db import connect  # noqa: E402


def test_keys_are_stored_as_hashes_only():
    conn = connect(":memory:")
    key = auth.create_key(conn, name="m", role="merchant", merchant_id="m1")
    stored = conn.execute("SELECT key_hash FROM api_keys").fetchone()["key_hash"]
    assert stored != key and key not in stored
    assert auth.lookup(conn, key).merchant_id == "m1"


def test_merchant_key_requires_merchant_id():
    with pytest.raises(ValueError):
        auth.create_key(connect(":memory:"), name="m", role="merchant")


def test_unknown_role_rejected():
    with pytest.raises(ValueError):
        auth.create_key(connect(":memory:"), name="x", role="admin")


def test_ops_key_has_no_merchant_scope():
    conn = connect(":memory:")
    key = auth.create_key(conn, name="ops", role="ops", merchant_id="ignored")
    p = auth.lookup(conn, key)
    assert p.role == "ops" and p.merchant_id is None
