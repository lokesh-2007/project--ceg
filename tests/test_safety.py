from pivaan import audit
from pivaan.service import PivaanService
from pivaan.resilience import CircuitBreaker
from pivaan.db import connect
from pivaan.psp import SimulatedPSP
from tests.conftest import make_payment


def test_kill_switch_holds_automatic_reversal_until_approved(svc):
    svc.pause_automation(by="ops-lead")
    p = make_payment(svc, n=30, outcome="debited_not_credited", merchant="kill-1")
    view = svc.tick(p["case_id"])
    assert view["state"] == "AWAITING_REVERSAL"
    assert view["decisions"][-1]["verdict"] == "NEEDS_APPROVAL"
    assert view["automation_paused"] is True
    view = svc.approve(p["case_id"], "analyst")
    assert view["state"] == "CLOSED"


def test_kill_switch_changes_are_audited(svc):
    svc.pause_automation(by="ops-lead")
    svc.request_resume(principal_id="id-a", name="ops-lead")
    svc.confirm_resume(principal_id="id-b", name="ops-b")
    assert svc.verify_audit()["ok"] is True
    kinds = [r["payload"] for r in svc.conn.execute(
        "SELECT payload FROM audit WHERE payload LIKE ?", ("%control.automation%",)).fetchall()]
    assert len(kinds) == 2


def test_merchant_daily_cap_requires_approval_beyond_the_limit(clock, psp, database_url):
    svc = PivaanService(connect(database_url), psp, clock, merchant_reversal_cap=1,
                        breaker=CircuitBreaker("p", reset_timeout=0), gateway_sleep=lambda _s: None)
    first = make_payment(svc, n=40, outcome="debited_not_credited", merchant="capped", vpa="a1@upi")
    assert svc.tick(first["case_id"])["state"] == "CLOSED"
    second = make_payment(svc, n=41, outcome="debited_not_credited", merchant="capped", vpa="a2@upi")
    view = svc.tick(second["case_id"])
    assert view["state"] == "AWAITING_REVERSAL"
    gates = {g["name"]: g for g in view["decisions"][-1]["gates"]}
    assert gates["merchant_daily_cap"]["needs_approval"] is True


def test_clean_database_has_no_invariant_violations(svc):
    p = make_payment(svc, n=50, outcome="success")
    svc.tick(p["case_id"])
    assert svc.invariants()["violations"] == []


def test_corrupted_state_is_detected_and_audited(svc):
    p = make_payment(svc, n=51, outcome="success")
    svc.tick(p["case_id"])
    svc.conn.execute("UPDATE cases SET compensation_paise = -500 WHERE id = ?", (p["case_id"],))
    result = svc.sweep()
    assert result["invariant_violations"] >= 1
    assert svc.invariants()["violations"][0]["check"] == "non_negative_compensation"
    assert any("invariant.violated" in r["payload"] for r in svc.conn.execute(
        "SELECT payload FROM audit").fetchall())
    assert svc.verify_audit()["ok"] is True
