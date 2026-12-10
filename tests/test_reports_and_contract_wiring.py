from fastapi.testclient import TestClient

from pivaan import auth
from pivaan.adapters.stub_partner import StubPartnerAdapter
from tests.test_hardening import client_for
from tests.test_webhooks import make_app


def test_stale_intent_report_is_csv_with_age(tmp_path):
    app, client = client_for(tmp_path)
    conn = app.state.service.conn
    ops = auth.create_key(conn, name="ops", role="ops")
    # An unconfirmed intent: the stub partner refuses every create.
    from pivaan.psp import TransientPSPError
    from tests.test_intents import FlakyCreatePSP
    from pivaan.service import PivaanService
    from pivaan.db import connect
    from pivaan.resilience import CircuitBreaker
    from tests.conftest import make_payment
    psp = FlakyCreatePSP(fail_times=999, created_anyway=False)
    svc = PivaanService(connect(str(tmp_path / "rep.db")), psp, app.state.service.clock,
                        breaker=CircuitBreaker("p", reset_timeout=0), gateway_sleep=lambda _s: None)
    make_payment(svc, n=950, outcome="success", merchant="rep-1")
    app.state.service.clock.advance(20 * 60)
    r = client.get("/api/reports/stale-intents.csv", headers={"X-API-Key": ops})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert r.text.splitlines()[0] == "payment_id,case_id,merchant_id,amount_paise,created_at,age_minutes"


def test_stub_partner_faults_are_consumed_in_order():
    psp = StubPartnerAdapter(faults={"status": ["timeout", "stale_pending"]})
    ref = psp.create_payment("pay_stub_1", outcome="success")
    import pytest
    from pivaan.psp import TransientPSPError
    with pytest.raises(TransientPSPError):
        psp.get_status(ref)
    assert psp.get_status(ref) == "PENDING"
    assert psp.get_status(ref) == "SUCCESS"
