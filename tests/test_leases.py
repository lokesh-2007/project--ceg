import pytest

from pivaan.service import Conflict
from pivaan.db import connect
from pivaan.service import PivaanService
from pivaan.resilience import CircuitBreaker
from pivaan.psp import SimulatedPSP
from tests.conftest import make_payment


def _replica(conn, clock, psp):
    """A second service instance sharing the database, like another pod."""
    return PivaanService(conn, psp, clock, breaker=CircuitBreaker("p", reset_timeout=0),
                         gateway_sleep=lambda _s: None)


def test_case_being_processed_elsewhere_cannot_be_ticked(svc):
    p = make_payment(svc, n=60, outcome="pending")
    svc.conn.execute("UPDATE cases SET lease_owner='other-pod', lease_until=? WHERE id=?",
                     ("9999-01-01T00:00:00.000000+00:00", p["case_id"]))
    with pytest.raises(Conflict):
        svc.tick(p["case_id"])


def test_expired_lease_can_be_reclaimed(svc, clock):
    p = make_payment(svc, n=61, outcome="pending")
    svc.conn.execute("UPDATE cases SET lease_owner='crashed-pod', lease_until=? WHERE id=?",
                     ("2000-01-01T00:00:00.000000+00:00", p["case_id"]))
    view = svc.tick(p["case_id"])
    assert view["state"] in ("PENDING", "STUCK")


def test_two_replicas_never_claim_the_same_case(svc, clock, psp, database_url):
    for n in range(70, 76):
        make_payment(svc, n=n, outcome="pending", merchant=f"m{n}", amount=1000 + n)
    # In-memory SQLite cannot be opened twice, so the second replica shares the connection.
    # PostgreSQL gets a genuinely separate connection.
    shared = svc.conn if database_url == ":memory:" else connect(database_url)
    other = _replica(shared, clock, psp)
    first = svc._claim_batch(3)
    second = other._claim_batch(10)
    assert len(first) == 3
    assert set(first).isdisjoint(second)
    assert len(first) + len(second) == 6


def test_releasing_a_lease_makes_the_case_claimable_again(svc):
    p = make_payment(svc, n=80, outcome="pending")
    ids = svc._claim_batch(10)
    assert p["case_id"] in ids
    for cid in ids:
        svc._release_lease(cid)
    assert p["case_id"] in svc._claim_batch(10)
