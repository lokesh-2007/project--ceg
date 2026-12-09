"""Tamper-evident audit (2.8). Runs without FastAPI."""
import hashlib
import json

from pivaan import audit
from pivaan.db import connect

SECRET = "a" * 40


def _seed(conn, n=3):
    for i in range(n):
        audit.append(conn, "case.approved", {"case_id": f"c{i}", "amount_paise": 1000 + i},
                     f"2026-12-07T10:00:0{i}+05:30")


def _rechain(conn):
    """What an attacker with full database write access can do: rewrite rows and recompute every hash."""
    prev = audit.GENESIS
    for row in conn.execute("SELECT seq, payload FROM audit ORDER BY seq").fetchall():
        digest = audit._digest(prev, row["payload"])
        conn.execute("UPDATE audit SET prev_hash=?, hash=? WHERE seq=?", (prev, digest, row["seq"]))
        prev = digest


def test_untouched_chain_verifies_and_head_signature_matches(database_url):
    conn = connect(database_url)
    _seed(conn)
    head = audit.verify(conn)["head"]
    sig = audit.sign_head(SECRET, head)
    assert audit.verify(conn)["ok"] is True
    assert audit.verify_head(SECRET, head, sig) is True


def test_single_row_edit_is_caught_by_the_chain(database_url):
    conn = connect(database_url)
    _seed(conn)
    conn.execute("UPDATE audit SET payload = replace(payload, '1001', '9999') WHERE seq = 2")
    assert audit.verify(conn)["ok"] is False


def test_full_rewrite_passes_the_chain_but_fails_the_anchored_head(database_url):
    """The attack the chain cannot see: rewrite history and recompute every hash."""
    conn = connect(database_url)
    _seed(conn)
    anchored_head = audit.verify(conn)["head"]
    anchored_sig = audit.sign_head(SECRET, anchored_head)   # published outside the database before the attack

    conn.execute("UPDATE audit SET payload = replace(payload, '1001', '9999') WHERE seq = 2")
    _rechain(conn)

    assert audit.verify(conn)["ok"] is True, "the chain alone is self-consistent after a full rewrite"
    new_head = audit.verify(conn)["head"]
    assert new_head != anchored_head
    assert audit.verify_head(SECRET, anchored_head, anchored_sig) is True   # the anchor still matches its own head
    assert audit.verify_head(SECRET, new_head, anchored_sig) is False       # but not the rewritten head


def test_head_signature_needs_the_secret(database_url):
    conn = connect(database_url)
    _seed(conn)
    head = audit.verify(conn)["head"]
    sig = audit.sign_head(SECRET, head)
    assert audit.verify_head("b" * 40, head, sig) is False
    assert audit.verify_head(SECRET, head, "") is False
    assert audit.verify_head(SECRET, head, None) is False


def test_signature_is_domain_separated_from_the_raw_hash(database_url):
    """A head signature must not equal a plain HMAC of the same hash, or it could be reused elsewhere."""
    import hmac
    head = hashlib.sha256(b"x").hexdigest()
    plain = hmac.new(SECRET.encode(), head.encode(), hashlib.sha256).hexdigest()
    assert audit.sign_head(SECRET, head) != plain
