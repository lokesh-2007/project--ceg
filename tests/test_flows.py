import pytest

from pivaan.service import Conflict
from pivaan.rules import CaseState as S
from tests.conftest import make_payment


def states(view):
    return [e["to_state"] for e in view["events"]]


def test_successful_payment_settles_and_closes(svc):
    p = make_payment(svc, outcome="success")
    view = svc.tick(p["case_id"])
    assert view["state"] == "CLOSED"
    assert states(view) == ["PENDING", "SETTLED", "CLOSED"]


def test_debited_not_credited_is_reversed_and_closed_in_one_tick(svc):
    p = make_payment(svc, outcome="debited_not_credited", mode="ok")
    view = svc.tick(p["case_id"])
    assert view["state"] == "CLOSED"
    assert states(view) == ["PENDING", "DEBITED_NOT_CREDITED", "AWAITING_REVERSAL",
                            "REVERSED", "CLOSED"]
    assert view["compensation_paise"] == 0
    assert [a["status"] for a in view["actions"]] == ["DONE"]


def test_pending_payment_becomes_stuck_then_settles(svc, clock, psp):
    p = make_payment(svc, outcome="pending")
    view = svc.tick(p["case_id"])
    assert view["state"] == "PENDING"
    clock.advance(200)
    view = svc.tick(p["case_id"])
    assert view["state"] == "STUCK"
    psp.resolve(svc._payment_row(p["payment_id"])["psp_ref"], "SUCCESS")
    view = svc.tick(p["case_id"])
    assert view["state"] == "CLOSED"


def test_reversal_errors_are_retried_then_escalated_with_complaint(svc, clock, psp):
    p = make_payment(svc, outcome="debited_not_credited", mode="fail")
    for _ in range(3):
        view = svc.tick(p["case_id"])
    assert view["state"] == "AWAITING_REVERSAL"
    assert view["actions"][0]["attempts"] == 3
    clock.advance(6 * 86400)                       # 27 Nov -> deadline 2 Dec; now 3 Dec
    view = svc.tick(p["case_id"])
    assert view["state"] == "ESCALATED"
    assert view["complaint"] is not None
    assert "RBI/2019-20/67" in view["complaint"]["body"]
    assert "[customer name]" in view["complaint"]["body"]


def test_partner_recovers_after_escalation_and_compensation_accrues(svc, clock, psp):
    p = make_payment(svc, outcome="debited_not_credited", mode="fail", kind="P2P")
    for _ in range(3):
        svc.tick(p["case_id"])
    clock.advance(3 * 86400)
    assert svc.tick(p["case_id"])["state"] == "ESCALATED"
    psp.set_reversal_mode(svc._payment_row(p["payment_id"])["psp_ref"], "ok")
    view = svc.tick(p["case_id"])
    assert view["state"] == "CLOSED"
    assert view["compensation_paise"] > 0


def test_retap_within_window_is_blocked(svc):
    make_payment(svc, n=1, outcome="pending")
    with pytest.raises(Conflict, match="retap blocked"):
        make_payment(svc, n=2, outcome="pending")


def test_same_idempotency_key_returns_original_payment(svc):
    first = make_payment(svc, n=7)
    again = make_payment(svc, n=7)
    assert again["duplicate"] is True
    assert again["payment_id"] == first["payment_id"]


def test_risk_burst_needs_human_approval_then_proceeds(svc, clock):
    cases = [make_payment(svc, n=10 + i, vpa="burst@upi", merchant=f"m{i}",
                          outcome="debited_not_credited") for i in range(6)]
    view = svc.tick(cases[-1]["case_id"])
    assert view["state"] == "AWAITING_REVERSAL"
    assert view["decisions"][-1]["verdict"] == "NEEDS_APPROVAL"
    view = svc.approve(cases[-1]["case_id"], "analyst-1")
    assert view["state"] == "CLOSED"
    assert view["approved"] is True


def test_sweep_moves_every_open_case(svc, clock):
    make_payment(svc, n=20, outcome="debited_not_credited", merchant="a")
    make_payment(svc, n=21, outcome="success", merchant="b")
    result = svc.sweep()
    assert result["ticked"] == 2
    assert all(svc.case_view(c)["state"] == "CLOSED" for c in result["case_ids"])
