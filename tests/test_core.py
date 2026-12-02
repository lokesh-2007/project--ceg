import pytest

from pivaan import reconcile as rc
from pivaan.customer import customer_message
from pivaan.errors import Conflict, PivaanError
from tests.conftest import make_payment


def test_reused_idempotency_key_with_different_details_is_refused(svc):
    make_payment(svc, n=500, merchant="ik-1", amount=1000)
    with pytest.raises(Conflict):
        svc.create_payment(idem_key="test-key-0500", payer_vpa="ravi@upi", merchant_id="ik-1",
                           amount_paise=2000, kind="MERCHANT")


def test_reused_idempotency_key_with_same_details_returns_original(svc):
    first = make_payment(svc, n=501, merchant="ik-2", amount=1000)
    again = make_payment(svc, n=501, merchant="ik-2", amount=1000)
    assert again["duplicate"] is True and again["payment_id"] == first["payment_id"]


def test_ops_can_void_an_unconfirmed_intent_with_evidence(svc):
    from tests.test_intents import FlakyCreatePSP
    from pivaan.service import PivaanService
    from pivaan.db import connect
    from pivaan.resilience import CircuitBreaker
    psp = FlakyCreatePSP(fail_times=999, created_anyway=False)
    s2 = PivaanService(connect(":memory:"), psp, svc.clock,
                       breaker=CircuitBreaker("p", reset_timeout=0), gateway_sleep=lambda _s: None)
    p = make_payment(s2, n=502, outcome="success")
    with pytest.raises(PivaanError):
        s2.resolve_stale_intent(p["payment_id"], principal_id="id-a", name="ops-a", note="short")
    out = s2.resolve_stale_intent(p["payment_id"], principal_id="id-a", name="ops-a",
                                  note="partner statement shows no record of this payment")
    assert out["status"] == "VOIDED"
    assert s2.case_view(p["case_id"])["state"] == "CLOSED"
    assert s2.verify_audit()["ok"] is True


def test_confirmed_payment_cannot_be_voided(svc):
    p = make_payment(svc, n=503, outcome="success")
    with pytest.raises(Conflict):
        svc.resolve_stale_intent(p["payment_id"], principal_id="id-a", name="ops-a",
                                 note="this should never be accepted")


def _late_reversal_case(svc, clock, psp, n, kind="P2P"):
    p = make_payment(svc, n=n, outcome="debited_not_credited", mode="fail", kind=kind,
                     merchant=f"late{n}")
    for _ in range(3):
        svc.tick(p["case_id"])
    clock.advance(3 * 86400)
    assert svc.tick(p["case_id"])["state"] == "ESCALATED"
    psp.set_reversal_mode(svc._payment_row(p["payment_id"])["psp_ref"], "ok")
    return p


def test_late_reversal_creates_owed_compensation_and_withdraws_complaint(svc, clock, psp):
    p = _late_reversal_case(svc, clock, psp, n=504)
    view = svc.tick(p["case_id"])
    assert view["state"] == "CLOSED" and view["compensation_paise"] > 0
    assert view["complaint"]["withdrawn_at"] is not None
    owed = svc.compensation_entries("OWED")
    assert len(owed) == 1 and owed[0]["amount_paise"] == view["compensation_paise"]
    assert svc.metrics()["compensation_owed_paise"] == view["compensation_paise"]


def test_compensation_credit_requires_a_reference_and_happens_once(svc, clock, psp):
    p = _late_reversal_case(svc, clock, psp, n=505)
    svc.tick(p["case_id"])
    entry = svc.compensation_entries("OWED")[0]
    with pytest.raises(PivaanError):
        svc.mark_compensation_credited(entry["id"], name="ops-a", reference="x")
    done = svc.mark_compensation_credited(entry["id"], name="ops-a", reference="NEFT-778812")
    assert done["status"] == "CREDITED"
    with pytest.raises(Conflict):
        svc.mark_compensation_credited(entry["id"], name="ops-a", reference="NEFT-778813")
    assert svc.metrics()["compensation_owed_paise"] == 0


def test_findings_are_stored_and_must_be_resolved_with_a_note(svc):
    from datetime import datetime
    from pivaan.clock import IST
    make_payment(svc, n=506, outcome="success", merchant="rec-x", amount=1500)
    csv_text = "psp_ref,amount_paise,status,settled_on\nSIMNOPE,999,CREDITED,2026-11-27\n"
    report = rc.reconcile(svc.conn, rc.parse_settlement_csv(csv_text), psp_status=svc.psp.get_status,
                          actor="ops", now=datetime(2026, 11, 28, 9, tzinfo=IST))
    open_items = rc.list_findings(svc.conn, "OPEN")
    assert open_items and all(f["run_id"] == report["run_id"] for f in open_items)
    fid = open_items[0]["id"]
    with pytest.raises(ValueError):
        rc.resolve_finding(svc.conn, fid, name="ops", note="ok", now=svc.clock.now())
    rc.resolve_finding(svc.conn, fid, name="ops", note="partner confirmed a duplicate test row", now=svc.clock.now())
    assert rc.list_findings(svc.conn, "OPEN") == [] or all(f["id"] != fid for f in rc.list_findings(svc.conn, "OPEN"))
    with pytest.raises(ValueError):
        rc.resolve_finding(svc.conn, fid, name="ops", note="resolving it twice should fail", now=svc.clock.now())


def test_retention_redacts_only_old_closed_payments(svc, clock):
    closed = make_payment(svc, n=507, outcome="success", merchant="ret-1")
    svc.tick(closed["case_id"])
    open_p = make_payment(svc, n=508, outcome="pending", merchant="ret-2")
    clock.advance(400 * 86400)
    changed = svc.redact_old_payments(older_than_days=365)
    assert changed == 1
    tokens = {r["id"]: r["payer_token"] for r in svc.conn.execute("SELECT id, payer_token FROM payments").fetchall()}
    assert tokens[closed["payment_id"]] == "redacted"
    assert tokens[open_p["payment_id"]] != "redacted"


def test_customers_get_plain_language_never_internal_states(svc):
    p = make_payment(svc, n=509, outcome="success")
    view = svc.tick(p["case_id"])
    assert view["customer"]["category"] == "completed"
    assert "CLOSED" not in view["customer"]["message"] and "_" not in view["customer"]["message"]
    for state in ["PENDING", "STUCK", "AWAITING_REVERSAL", "ESCALATED", "REVERSED", "UNKNOWN"]:
        assert customer_message(state)["message"]


def test_ops_only_endpoints_refuse_merchants(tmp_path):
    from fastapi.testclient import TestClient
    from pivaan import auth
    from tests.test_webhooks import make_app
    app = make_app(tmp_path)
    client = TestClient(app)
    merchant = auth.create_key(app.state.service.conn, name="m", role="merchant", merchant_id="x1")
    h = {"X-API-Key": merchant}
    for method, path in [("GET", "/api/compensation"), ("GET", "/api/reconciliation/findings"),
                         ("POST", "/api/maintenance/redact"), ("POST", "/api/intents/x/void")]:
        body = {"note": "some evidence text"} if method == "POST" and "void" in path else None
        assert client.request(method, path, headers=h, json=body).status_code == 403
