from pivaan import audit
from tests.conftest import make_payment


def test_audit_chain_verifies_after_activity(svc):
    p = make_payment(svc, outcome="debited_not_credited")
    svc.tick(p["case_id"])
    result = svc.verify_audit()
    assert result["ok"] is True
    assert result["checked"] > 0


def test_tampering_with_an_audit_row_is_detected(svc):
    p = make_payment(svc, outcome="debited_not_credited")
    svc.tick(p["case_id"])
    target = svc.conn.execute(
        "SELECT seq FROM audit WHERE payload LIKE ? ORDER BY seq LIMIT 1", ("%REVERSED%",)).fetchone()["seq"]
    svc.conn.execute("UPDATE audit SET payload = replace(payload, 'REVERSED', 'PENDING') WHERE seq = ?",
                     (target,))
    result = svc.verify_audit()
    assert result["ok"] is False
    assert result["broken_at_seq"] == target


def test_audit_head_changes_with_every_event(svc):
    before = audit.anchor_head(svc.conn)
    make_payment(svc, outcome="success")
    assert audit.anchor_head(svc.conn) != before


def test_raw_vpa_is_never_stored(svc):
    make_payment(svc, vpa="secret.person@examplebank")
    dump = "\n".join(
        str(tuple(r.values()) if isinstance(r, dict) else tuple(r))
        for table in ("payments", "cases", "case_events", "decisions", "audit", "outbox", "actions")
        for r in svc.conn.execute(f"SELECT * FROM {table}").fetchall())
    assert "secret.person" not in dump


def test_outbox_is_drained_once(svc):
    p = make_payment(svc, outcome="success")
    svc.tick(p["case_id"])
    sent = []
    first = svc.drain_outbox(lambda topic, payload: sent.append((topic, payload)))
    second = svc.drain_outbox(lambda topic, payload: sent.append((topic, payload)))
    assert first > 0 and second == 0
    assert {t for t, _ in sent} == {"case.transition"}
