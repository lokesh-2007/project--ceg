"""Intent-then-confirm payment creation: a crash or partner timeout cannot leave a
debited payment without a local record."""
from datetime import timedelta

import pytest

from pivaan.psp import SimulatedPSP, TransientPSPError
from pivaan.resilience import DBCircuitBreaker
from pivaan.service import PivaanService
from pivaan.db import connect
from tests.conftest import make_payment


class FlakyCreatePSP(SimulatedPSP):
    """Partner whose create call times out for the first N attempts, but the payment
    may still have been created on the partner side (the dangerous case)."""

    def __init__(self, fail_times: int, created_anyway: bool = True):
        super().__init__()
        self.fail_times = fail_times
        self.created_anyway = created_anyway

    def create_payment(self, local_id, **kwargs):
        if self.fail_times > 0:
            self.fail_times -= 1
            if self.created_anyway:
                super().create_payment(local_id, **kwargs)   # created, but the reply was lost
            raise TransientPSPError("timeout waiting for partner reply")
        return super().create_payment(local_id, **kwargs)


def test_partner_timeout_leaves_intent_not_a_lost_payment(clock, database_url):
    psp = FlakyCreatePSP(fail_times=99, created_anyway=False)
    svc = PivaanService(connect(database_url), psp, clock, gateway_sleep=lambda _s: None)
    result = make_payment(svc, n=100, outcome="success")
    assert result["status"] == "INTENT"
    row = svc._payment_row(result["payment_id"])
    assert row["status"] == "INTENT" and row["psp_ref"].startswith("INTENT:")
    assert svc.case_view(result["case_id"])["state"] == "PENDING"


def test_recovery_confirms_without_double_creating(clock, database_url):
    from pivaan.resilience import CircuitBreaker
    psp = FlakyCreatePSP(fail_times=3, created_anyway=True)
    # The breaker opens after the first failed call. A zero cooldown lets recovery probe
    # right away, so this test checks idempotency rather than cooldown timing.
    svc = PivaanService(connect(database_url), psp, clock, gateway_sleep=lambda _s: None,
                        breaker=CircuitBreaker("partner", failure_threshold=3, reset_timeout=0))
    result = make_payment(svc, n=101, outcome="success")
    assert result["status"] == "INTENT"
    svc.sweep()                                   # recovery happens through the normal sweep
    row = svc._payment_row(result["payment_id"])
    assert row["status"] == "CONFIRMED"
    assert svc.case_view(result["case_id"])["state"] == "CLOSED"
    assert len(psp._payments) == 1                # the partner holds exactly one payment


def test_duplicate_request_returns_the_same_intent(clock, database_url):
    psp = FlakyCreatePSP(fail_times=99, created_anyway=False)
    svc = PivaanService(connect(database_url), psp, clock, gateway_sleep=lambda _s: None)
    first = make_payment(svc, n=102, outcome="success")
    again = make_payment(svc, n=102, outcome="success")
    assert again["duplicate"] is True and again["payment_id"] == first["payment_id"]


def test_stale_intents_are_listed_for_ops(clock, database_url):
    psp = FlakyCreatePSP(fail_times=99, created_anyway=False)
    svc = PivaanService(connect(database_url), psp, clock, gateway_sleep=lambda _s: None)
    result = make_payment(svc, n=103, outcome="success")
    assert svc.stale_intents() == []
    clock.advance(16 * 60)
    stale = svc.stale_intents()
    assert [s["payment_id"] for s in stale] == [result["payment_id"]]


def test_simulated_partner_create_is_idempotent_on_local_id():
    psp = SimulatedPSP()
    a = psp.create_payment("pay_same", outcome="success")
    b = psp.create_payment("pay_same", outcome="success")
    assert a == b and len(psp._payments) == 1


# --------------------------------------------------------- shared breaker
def test_breaker_state_is_shared_between_replicas(clock, database_url):
    shared = connect(database_url)
    other_conn = shared if database_url == ":memory:" else connect(database_url)
    a = DBCircuitBreaker(shared, "partner", failure_threshold=2, reset_timeout=60, clock=clock)
    b = DBCircuitBreaker(other_conn, "partner", failure_threshold=2, reset_timeout=60, clock=clock)
    assert a.allow() and b.allow()
    a.record_failure()
    a.record_failure()                            # replica A trips the breaker
    assert b.allow() is False                     # replica B sees it immediately
    assert b.snapshot()["state"] == "open"


def test_only_one_half_open_probe_runs_across_replicas(clock, database_url):
    shared = connect(database_url)
    other_conn = shared if database_url == ":memory:" else connect(database_url)
    a = DBCircuitBreaker(shared, "partner", failure_threshold=1, reset_timeout=10, clock=clock)
    b = DBCircuitBreaker(other_conn, "partner", failure_threshold=1, reset_timeout=10, clock=clock)
    a.record_failure()
    clock.advance(11)
    assert a.allow() is True                      # A gets the probe
    assert b.allow() is False                     # B must wait for the probe result
    a.record_success()
    assert b.allow() is True


def test_crashed_probe_expires_and_another_replica_can_take_over(clock, database_url):
    shared = connect(database_url)
    other_conn = shared if database_url == ":memory:" else connect(database_url)
    a = DBCircuitBreaker(shared, "partner", failure_threshold=1, reset_timeout=10,
                         probe_seconds=30, clock=clock)
    b = DBCircuitBreaker(other_conn, "partner", failure_threshold=1, reset_timeout=10,
                         probe_seconds=30, clock=clock)
    a.record_failure()
    clock.advance(11)
    assert a.allow() is True                      # A starts a probe and then crashes
    clock.advance(31)
    assert b.allow() is True                      # the probe expired; B takes over


# --------------------------------------------------- two-person resume
def test_resume_needs_a_second_operator(svc):
    svc.pause_automation(by="ops-a")
    svc.request_resume(principal_id="id-a", name="ops-a")
    from pivaan.errors import Forbidden
    with pytest.raises(Forbidden):
        svc.confirm_resume(principal_id="id-a", name="ops-a")
    assert svc.confirm_resume(principal_id="id-b", name="ops-b")["automation_paused"] is False


def test_resume_request_expires(svc, clock):
    svc.pause_automation(by="ops-a")
    svc.request_resume(principal_id="id-a", name="ops-a")
    clock.advance(2 * 3600)
    from pivaan.errors import Conflict
    with pytest.raises(Conflict):
        svc.confirm_resume(principal_id="id-b", name="ops-b")


def test_confirm_without_request_is_rejected(svc):
    svc.pause_automation(by="ops-a")
    from pivaan.errors import Conflict
    with pytest.raises(Conflict):
        svc.confirm_resume(principal_id="id-b", name="ops-b")


def test_cannot_request_resume_when_not_paused(svc):
    from pivaan.errors import Conflict
    with pytest.raises(Conflict):
        svc.request_resume(principal_id="id-a", name="ops-a")
