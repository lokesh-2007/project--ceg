"""Deterministic action gates (2.8): an in-flight reversal is never re-requested or escalated.

Runs without FastAPI. Counts partner calls to prove a payment cannot be reversed twice.
"""
from pivaan.service import ACTION_KEYS
from tests.conftest import make_payment


def _counting(psp):
    calls = []
    real = psp.request_reversal

    def counting(key, ref):
        calls.append(key)
        return real(key, ref)

    psp.request_reversal = counting
    return calls


def test_pending_reversal_is_not_requested_twice(svc, psp):
    p = make_payment(svc, n=960, outcome="debited_not_credited", mode="never")
    calls = _counting(psp)
    svc.tick(p["case_id"])   # partner accepts but does not confirm: action row becomes PENDING
    svc.tick(p["case_id"])
    svc.tick(p["case_id"])
    assert len(calls) == 1, f"reversal requested {len(calls)} times while in flight"
    assert svc._reversal_in_flight(p["case_id"]) is True


def test_escalation_is_held_while_a_reversal_is_in_flight(svc, psp, clock):
    p = make_payment(svc, n=961, outcome="debited_not_credited", mode="never")
    svc.tick(p["case_id"])            # reversal now in flight
    clock.advance(10 * 24 * 3600)     # well past every deadline
    svc.tick(p["case_id"])
    escalation_key = ACTION_KEYS["ESCALATE"].format(p["case_id"])
    row = svc.conn.execute("SELECT status FROM actions WHERE key=?", (escalation_key,)).fetchone()
    assert row is None, "no complaint may be filed about a payment that is being reversed"


def test_reversal_is_requested_normally_when_nothing_is_in_flight(svc, psp):
    p = make_payment(svc, n=962, outcome="debited_not_credited", mode="ok")
    calls = _counting(psp)
    svc.tick(p["case_id"])
    assert len(calls) == 1
    assert svc._reversal_in_flight(p["case_id"]) is False


def test_reversal_request_failure_does_not_block_retry(svc, psp):
    """A transient failure leaves no PENDING row, so the next tick may retry. The hold must not cause a deadlock."""
    p = make_payment(svc, n=963, outcome="debited_not_credited", mode="fail")
    svc.tick(p["case_id"])
    assert svc._reversal_in_flight(p["case_id"]) is False
