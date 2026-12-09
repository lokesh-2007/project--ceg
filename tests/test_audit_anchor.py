"""Audit anchors published outside the database (2.10). Runs without FastAPI."""
import pytest

from pivaan import audit, audit_anchor
from pivaan.db import connect

SECRET = "s" * 40


def _seed(conn, n=4):
    for i in range(n):
        audit.append(conn, "case.approved", {"case_id": f"c{i}", "amount_paise": 1000 + i},
                     f"2026-12-07T10:00:0{i}+05:30")


def _rechain(conn):
    prev = audit.GENESIS
    for row in conn.execute("SELECT seq, payload FROM audit ORDER BY seq").fetchall():
        digest = audit._digest(prev, row["payload"])
        conn.execute("UPDATE audit SET prev_hash=?, hash=? WHERE seq=?", (prev, digest, row["seq"]))
        prev = digest


def test_clean_chain_passes_check(database_url, tmp_path):
    conn = connect(database_url)
    _seed(conn)
    sink = tmp_path / "anchors.jsonl"
    audit_anchor.publish(conn, SECRET, sink, "2026-12-07T12:00:00+05:30")
    report = audit_anchor.check(conn, SECRET, sink)
    assert report["ok"] is True and report["anchors"] == 1


def test_growing_chain_still_passes_earlier_anchors(database_url, tmp_path):
    conn = connect(database_url)
    _seed(conn, 2)
    sink = tmp_path / "anchors.jsonl"
    audit_anchor.publish(conn, SECRET, sink, "t1")
    _seed(conn, 3)
    audit_anchor.publish(conn, SECRET, sink, "t2")
    assert audit_anchor.check(conn, SECRET, sink)["ok"] is True


def test_full_rewrite_is_caught_by_the_anchor(database_url, tmp_path):
    """The attack audit.verify cannot see: rewrite history and recompute every hash."""
    conn = connect(database_url)
    _seed(conn)
    sink = tmp_path / "anchors.jsonl"
    audit_anchor.publish(conn, SECRET, sink, "t1")

    conn.execute("UPDATE audit SET payload = replace(payload, '1001', '9999') WHERE seq = 2")
    _rechain(conn)

    assert audit.verify(conn)["ok"] is True               # the chain alone is fooled
    report = audit_anchor.check(conn, SECRET, sink)
    assert report["ok"] is False
    assert any("no longer matches" in p for p in report["problems"])


def test_attacker_who_also_rewrites_the_anchor_needs_the_secret(database_url, tmp_path):
    conn = connect(database_url)
    _seed(conn)
    sink = tmp_path / "anchors.jsonl"
    audit_anchor.publish(conn, SECRET, sink, "t1")
    conn.execute("UPDATE audit SET payload = replace(payload, '1001', '9999') WHERE seq = 2")
    _rechain(conn)
    forged_head = audit.verify(conn)["head"]
    import json
    forged = {"at": "t1", "checked": 4, "head": forged_head, "sig": audit.sign_head("x" * 40, forged_head)}
    sink.write_text(json.dumps(forged) + "\n")
    report = audit_anchor.check(conn, SECRET, sink)
    assert report["ok"] is False and any("signature" in p for p in report["problems"])


def test_publish_refuses_a_broken_chain(database_url, tmp_path):
    conn = connect(database_url)
    _seed(conn)
    conn.execute("UPDATE audit SET payload = replace(payload, '1001', '9999') WHERE seq = 2")
    with pytest.raises(audit_anchor.AnchorError):
        audit_anchor.publish(conn, SECRET, tmp_path / "a.jsonl", "t")
    assert not (tmp_path / "a.jsonl").exists()


def test_short_secret_is_refused(database_url, tmp_path):
    conn = connect(database_url)
    _seed(conn, 1)
    with pytest.raises(audit_anchor.AnchorError):
        audit_anchor.publish(conn, "short", tmp_path / "a.jsonl", "t")


def test_count_going_backwards_is_reported(database_url, tmp_path):
    conn = connect(database_url)
    _seed(conn)
    sink = tmp_path / "anchors.jsonl"
    audit_anchor.publish(conn, SECRET, sink, "t1")
    _seed(conn, 2)
    audit_anchor.publish(conn, SECRET, sink, "t2")
    lines = sink.read_text().splitlines()
    sink.write_text("\n".join([lines[1], lines[0]]) + "\n")
    report = audit_anchor.check(conn, SECRET, sink)
    assert any("backwards" in p for p in report["problems"])
