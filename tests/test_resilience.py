import random

import pytest

from pivaan.psp import PermanentPSPError, TransientPSPError
from pivaan.resilience import CircuitBreaker, CircuitOpen, PSPGateway, full_jitter_backoff


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def test_full_jitter_stays_within_capped_exponential_bounds():
    rng = random.Random(7)
    for attempt in range(8):
        delay = full_jitter_backoff(attempt, base=0.2, cap=2.0, rng=rng)
        assert 0.0 <= delay <= min(2.0, 0.2 * 2 ** attempt)


def test_breaker_opens_after_threshold_and_fails_fast():
    clock = Clock()
    b = CircuitBreaker("p", failure_threshold=2, reset_timeout=10, monotonic=clock)
    b.record_failure()
    assert b.allow()
    b.record_failure()
    assert b.state == CircuitBreaker.OPEN and not b.allow()


def test_half_open_allows_one_probe_then_closes_on_success():
    clock = Clock()
    b = CircuitBreaker("p", failure_threshold=1, reset_timeout=10, monotonic=clock)
    b.record_failure()
    clock.t = 11
    assert b.allow()                       # the probe
    assert not b.allow()                   # no second probe while it is in flight
    b.record_success()
    assert b.state == CircuitBreaker.CLOSED and b.allow()


def test_failed_probe_reopens_the_breaker():
    clock = Clock()
    b = CircuitBreaker("p", failure_threshold=1, reset_timeout=10, monotonic=clock)
    b.record_failure()
    clock.t = 11
    assert b.allow()
    b.record_failure()
    assert b.state == CircuitBreaker.OPEN and not b.allow()


class ScriptedPSP:
    def __init__(self, script):
        self.script = list(script)
        self.calls = 0

    def get_status(self, ref):
        self.calls += 1
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def gateway(psp, *, max_attempts=3, threshold=5):
    return PSPGateway(psp, CircuitBreaker("p", failure_threshold=threshold, reset_timeout=60,
                                          monotonic=Clock()),
                      max_attempts=max_attempts, sleep=lambda _s: None, rng=random.Random(1))


def test_transient_errors_are_retried_until_success():
    psp = ScriptedPSP([TransientPSPError("t"), TransientPSPError("t"), "FAILED"])
    assert gateway(psp).get_status("ref") == "FAILED"
    assert psp.calls == 3


def test_permanent_errors_are_not_retried():
    psp = ScriptedPSP([PermanentPSPError("no such payment")])
    with pytest.raises(PermanentPSPError):
        gateway(psp).get_status("ref")
    assert psp.calls == 1


def test_open_breaker_stops_calls_to_the_partner():
    psp = ScriptedPSP([TransientPSPError("t")] * 10)
    g = gateway(psp, max_attempts=3, threshold=3)
    with pytest.raises(TransientPSPError):
        g.get_status("ref")
    calls_before = psp.calls
    with pytest.raises(CircuitOpen):
        g.get_status("ref")
    assert psp.calls == calls_before          # no partner call while open
