"""Behaviour under the faults a real partner produces. Runs through the full service."""
import pytest

from pivaan.adapters.stub_partner import StubPartnerAdapter
from pivaan.db import connect
from pivaan.resilience import CircuitBreaker
from pivaan.service import PivaanService
from tests.conftest import make_payment


def service_with(faults, clock, database_url):
    psp = StubPartnerAdapter(faults=faults)
    svc = PivaanService(connect(database_url), psp, clock,
                        breaker=CircuitBreaker("partner", failure_threshold=10, reset_timeout=0),
                        gateway_sleep=lambda _s: None)
    return svc, psp


def test_create_timeout_after_partner_processed_still_yields_one_payment(clock, database_url):
    svc, psp = service_with({"create": ["timeout_after_create", "timeout_after_create"]}, clock, database_url)
    p = make_payment(svc, n=900, outcome="success")
    svc.sweep()
    assert svc._payment_row(p["payment_id"])["status"] == "CONFIRMED"
    assert len(psp._payments) == 1


def test_stale_pending_status_does_not_reopen_a_settled_case(clock, database_url):
    svc, psp = service_with({"status": ["stale_pending"]}, clock, database_url)
    p = make_payment(svc, n=901, outcome="success")
    svc.tick(p["case_id"])
    svc.tick(p["case_id"])
    assert svc.case_view(p["case_id"])["state"] == "CLOSED"


def test_reversal_timeout_is_retried_with_the_same_key(clock, database_url):
    svc, psp = service_with({"reversal": ["timeout", "timeout"]}, clock, database_url)
    p = make_payment(svc, n=902, outcome="debited_not_credited", merchant="fault-rev")
    for _ in range(4):
        svc.tick(p["case_id"])
    view = svc.case_view(p["case_id"])
    assert view["state"] == "CLOSED"
    keys = {a["key"] for a in view["actions"]}
    assert keys == {f"rev:{p['case_id']}"}           # one logical action, retried under one key
