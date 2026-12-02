import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from pivaan import auth, webhooks  # noqa: E402
from pivaan.api import create_app  # noqa: E402
from pivaan.config import Settings  # noqa: E402

SECRET = "w" * 40


def make_app(tmp_path, psp=None):
    settings = Settings(env="development", database_url=str(tmp_path / "w.db"), simulator=True,
                        sweep_seconds=0, token_secret="t" * 40, stuck_after_seconds=120,
                        merchant_reversal_cap=50, breaker_failures=3, breaker_reset_seconds=30,
                        webhook_secret=SECRET, log_level="WARNING")
    return create_app(settings, db_path=str(tmp_path / "w.db"), psp=psp, simulator=True, sweep_seconds=0)


def app_epoch(app) -> int:
    """Webhook timestamps are checked against the app's clock, so tests sign with that clock."""
    return int(app.state.service.clock.now().timestamp())


def signed(body: dict, *, ts=None, secret=SECRET, epoch=None):
    raw = json.dumps(body).encode()
    ts = int(ts if ts is not None else epoch)
    return raw, {"x-pivaan-timestamp": str(ts), "x-pivaan-signature": webhooks.sign(secret, ts, raw),
                 "content-type": "application/json"}


def test_valid_event_is_applied_and_duplicate_is_acknowledged(tmp_path):
    app = make_app(tmp_path)
    client = TestClient(app)
    svc = app.state.service
    conn = svc.conn
    merchant = auth.create_key(conn, name="m", role="merchant", merchant_id="wm")
    r = client.post("/api/payments", headers={"X-API-Key": merchant}, json={
        "idem_key": "webhook-api-01", "payer_vpa": "w@upi", "merchant_id": "x", "amount_paise": 800,
        "kind": "MERCHANT", "sim_outcome": "pending"})
    psp_ref = svc._payment_row(r.json()["payment_id"])["psp_ref"]
    raw, headers = signed({"event_id": "evt-api-1", "type": "payment.status",
                           "data": {"psp_ref": psp_ref, "status": "SUCCESS"}}, epoch=app_epoch(app))
    first = client.post("/api/webhooks/partner", content=raw, headers=headers)
    assert first.status_code == 200 and first.json()["applied"] is True
    again = client.post("/api/webhooks/partner", content=raw, headers=headers)
    assert again.json()["duplicate"] is True
    assert svc.case_view(r.json()["case_id"])["state"] == "CLOSED"


def test_bad_signature_and_stale_timestamp_are_rejected(tmp_path):
    app = make_app(tmp_path)
    client = TestClient(app)
    epoch = app_epoch(app)
    body = {"event_id": "evt-bad-1", "type": "payment.status", "data": {"psp_ref": "x", "status": "SUCCESS"}}
    raw, headers = signed(body, secret="x" * 40, epoch=epoch)      # wrong key
    assert client.post("/api/webhooks/partner", content=raw, headers=headers).status_code == 401
    raw, headers = signed(body, epoch=epoch - 3600)                # too old
    assert client.post("/api/webhooks/partner", content=raw, headers=headers).status_code == 401
    assert client.post("/api/webhooks/partner", content=b"{}", headers={}).status_code == 401


def test_unknown_payment_reference_is_recorded_not_applied(tmp_path):
    app = make_app(tmp_path)
    client = TestClient(app)
    raw, headers = signed({"event_id": "evt-unknown", "type": "payment.status",
                           "data": {"psp_ref": "NOPE", "status": "FAILED"}}, epoch=app_epoch(app))
    r = client.post("/api/webhooks/partner", content=raw, headers=headers)
    assert r.json() == {"duplicate": False, "applied": False}


def test_malformed_events_are_rejected_before_any_state_change():
    secret = SECRET
    for bad in [b'{"event_id":"e","type":"other","data":{"psp_ref":"x","status":"SUCCESS"}}',
                b'{"event_id":"e","type":"payment.status","data":{"psp_ref":"x","status":"MAYBE"}}',
                b'not json']:
        ts = int(time.time())
        with pytest.raises(webhooks.WebhookError):
            webhooks.verify_and_parse(secret, timestamp_header=str(ts),
                                      signature_header=webhooks.sign(secret, ts, bad),
                                      body=bad, now_epoch=ts)


def test_metrics_are_ops_only_and_in_prometheus_format(tmp_path):
    app = make_app(tmp_path)
    client = TestClient(app)
    conn = app.state.service.conn
    ops = auth.create_key(conn, name="ops", role="ops")
    merchant = auth.create_key(conn, name="m", role="merchant", merchant_id="mm")
    assert client.get("/api/metrics", headers={"X-API-Key": merchant}).status_code == 403
    text = client.get("/api/metrics", headers={"X-API-Key": ops}).text
    assert "# TYPE pivaan_cases gauge" in text
    assert "pivaan_invariant_violations 0" in text
    assert "pivaan_partner_circuit_open 0" in text
