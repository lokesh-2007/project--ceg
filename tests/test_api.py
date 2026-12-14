import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from pivaan import auth  # noqa: E402
from pivaan.api import create_app  # noqa: E402


@pytest.fixture
def env(tmp_path):
    app = create_app(db_path=str(tmp_path / "t.db"), simulator=True, sweep_seconds=0)
    conn = app.state.service.conn
    keys = {
        "chai": auth.create_key(conn, name="chai", role="merchant", merchant_id="chai-07"),
        "auto": auth.create_key(conn, name="auto", role="merchant", merchant_id="auto-3"),
        "ops": auth.create_key(conn, name="ops", role="ops"),
    }
    return TestClient(app), keys


def h(key):
    return {"X-API-Key": key}


def payment(**overrides):
    body = {"idem_key": "http-test-0001", "payer_vpa": "a@upi", "merchant_id": "ignored",
            "amount_paise": 4000, "kind": "MERCHANT", "sim_outcome": "debited_not_credited"}
    body.update(overrides)
    return body


def test_health_is_public(env):
    client, _ = env
    assert client.get("/api/health").json()["ok"] is True


def test_end_to_end_with_merchant_and_ops_keys(env):
    client, keys = env
    r = client.post("/api/payments", json=payment(), headers=h(keys["chai"]))
    assert r.status_code == 200
    case_id = r.json()["case_id"]
    assert client.post(f"/api/cases/{case_id}/tick", headers=h(keys["chai"])).json()["state"] == "CLOSED"
    assert client.get("/api/audit/verify", headers=h(keys["ops"])).json()["ok"] is True
    assert client.get("/").status_code == 200


def test_requests_without_or_with_bad_keys_are_rejected(env):
    client, _ = env
    assert client.get("/api/cases").status_code == 401
    assert client.get("/api/cases", headers=h("pvk_nope")).status_code == 401


def test_merchant_cannot_read_another_merchants_case(env):
    client, keys = env
    case_id = client.post("/api/payments", json=payment(), headers=h(keys["chai"])).json()["case_id"]
    assert client.get(f"/api/cases/{case_id}", headers=h(keys["auto"])).status_code == 404
    assert client.post(f"/api/cases/{case_id}/tick", headers=h(keys["auto"])).status_code == 404
    listed = client.get("/api/cases", headers=h(keys["auto"])).json()["cases"]
    assert listed == []


def test_ops_sees_all_cases(env):
    client, keys = env
    client.post("/api/payments", json=payment(idem_key="http-test-a001"), headers=h(keys["chai"]))
    client.post("/api/payments", json=payment(idem_key="http-test-b001", payer_vpa="b@upi",
                                              merchant_id="x"), headers=h(keys["auto"]))
    assert len(client.get("/api/cases", headers=h(keys["ops"])).json()["cases"]) == 2


def test_merchant_cannot_choose_another_tenant_via_body(env):
    client, keys = env
    r = client.post("/api/payments", json=payment(merchant_id="auto-3"), headers=h(keys["chai"]))
    case_id = r.json()["case_id"]
    # The merchant view omits the merchant id; ops confirms the tenant that was recorded.
    assert "merchant_id" not in client.get(f"/api/cases/{case_id}", headers=h(keys["chai"])).json()
    ops_view = client.get(f"/api/cases/{case_id}", headers=h(keys["ops"])).json()
    assert ops_view["merchant_id"] == "chai-07"


def test_only_ops_can_approve_sweep_and_verify(env):
    client, keys = env
    case_id = client.post("/api/payments", json=payment(), headers=h(keys["chai"])).json()["case_id"]
    assert client.post(f"/api/cases/{case_id}/approve", json={"approver": "x"},
                       headers=h(keys["chai"])).status_code == 403
    assert client.post("/api/sweep", headers=h(keys["chai"])).status_code == 403
    assert client.get("/api/audit/verify", headers=h(keys["chai"])).status_code == 403
    assert client.post("/api/sweep", headers=h(keys["ops"])).status_code == 200


def test_ops_cannot_create_payments(env):
    client, keys = env
    assert client.post("/api/payments", json=payment(), headers=h(keys["ops"])).status_code == 403


def test_simulator_endpoints_absent_when_disabled(tmp_path):
    app = create_app(db_path=str(tmp_path / "p.db"), simulator=False, sweep_seconds=0)
    key = auth.create_key(app.state.service.conn, name="ops", role="ops")
    client = TestClient(app)
    assert client.post("/api/clock/advance", json={"seconds": 60},
                       headers=h(key)).status_code == 404
    merchant = auth.create_key(app.state.service.conn, name="m", role="merchant", merchant_id="m1")
    r = client.post("/api/payments", json=payment(), headers=h(merchant))
    assert r.status_code == 400


def test_validation_errors(env):
    client, keys = env
    bad = client.post("/api/payments", json={"idem_key": "x"}, headers=h(keys["chai"]))
    assert bad.status_code == 422
    assert client.get("/api/cases/case_missing", headers=h(keys["ops"])).status_code == 404


def test_revoked_key_stops_working(env):
    client, keys = env
    app_conn = client.app.state.service.conn
    assert auth.revoke_key(app_conn, keys["chai"]) is True
    assert client.get("/api/cases", headers=h(keys["chai"])).status_code == 401


def test_readiness_and_request_id(env):
    client, keys = env
    r = client.get("/api/ready")
    assert r.status_code == 200 and r.json()["ready"] is True
    r = client.get("/api/health", headers={"x-request-id": "trace-123"})
    assert r.headers["x-request-id"] == "trace-123"


def test_reconciliation_endpoints_are_ops_only(env):
    client, keys = env
    csv_body = {"csv": "psp_ref,amount_paise,status,settled_on\nSIMX,1,CREDITED,2026-11-27\n"}
    assert client.post("/api/reconciliation/runs", json=csv_body,
                       headers=h(keys["chai"])).status_code == 403
    r = client.post("/api/reconciliation/runs", json=csv_body, headers=h(keys["ops"]))
    assert r.status_code == 200
    run_id = r.json()["run_id"]
    assert client.get(f"/api/reconciliation/runs/{run_id}", headers=h(keys["ops"])).json()["run_id"] == run_id
    bad = client.post("/api/reconciliation/runs", json={"csv": "nope\n1\n"}, headers=h(keys["ops"]))
    assert bad.status_code == 422


def test_intent_returns_202_and_resume_needs_two_operators(tmp_path):
    from pivaan.psp import SimulatedPSP
    from tests.test_intents import FlakyCreatePSP
    app = create_app(db_path=str(tmp_path / "i.db"), psp=FlakyCreatePSP(fail_times=99, created_anyway=False),
                     simulator=True, sweep_seconds=0)
    conn = app.state.service.conn
    ops_a = auth.create_key(conn, name="ops-a", role="ops")
    ops_b = auth.create_key(conn, name="ops-b", role="ops")
    merchant = auth.create_key(conn, name="m", role="merchant", merchant_id="m9")
    client = TestClient(app)
    r = client.post("/api/payments", json=payment(idem_key="intent-api-0001", sim_outcome="success"),
                    headers=h(merchant))
    assert r.status_code == 202 and r.json()["status"] == "INTENT"
    assert client.post("/api/controls/automation", json={"paused": True}, headers=h(ops_a)).status_code == 200
    assert client.post("/api/controls/automation", json={"paused": False}, headers=h(ops_a)).status_code == 409
    assert client.post("/api/controls/resume/request", headers=h(ops_a)).status_code == 200
    assert client.post("/api/controls/resume/confirm", headers=h(ops_a)).status_code == 403
    assert client.post("/api/controls/resume/confirm", headers=h(ops_b)).status_code == 200
    assert client.get("/api/partner/circuit", headers=h(ops_a)).json()["state"] in ("closed", "open")
    assert client.get("/api/intents/stale", headers=h(merchant)).status_code == 403
