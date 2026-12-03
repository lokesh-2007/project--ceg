"""Partner adapter contract. Every adapter that implements pivaan.psp.PSPAdapter must pass these.

To check a new adapter (for example, the partner's sandbox), add one entry to ADAPTERS below.
A failure here means the adapter does not meet the contract. If the partner really behaves
differently, record that as a partner-specific mapping in the adapter, not as a change to these tests.

Contract:
  C1  create_payment is idempotent on local_id: a retry returns the same reference.
  C2  get_status maps the partner's answer onto SUCCESS, FAILED (debited, not credited) or PENDING.
  C3  request_reversal on a FAILED payment completes once; the same idempotency key returns the
      same result and never reverses twice.
  C4  a reversal the partner has accepted but not completed reports PENDING, not REVERSED.
  C5  reversing a payment that is not debited-not-credited is a permanent error.
  C6  a partner-side failure during reversal is a transient error (retry-safe).
  C7  an unknown reference is a permanent error.
"""
from __future__ import annotations

import pytest

from pivaan.adapters.http_partner import HttpPSPAdapter
from pivaan.adapters.stub_partner import StubPartner
from pivaan.psp import (FAILED, PENDING, REVERSED, SUCCESS, PermanentPSPError, SimulatedPSP,
                        TransientPSPError)


class Harness:
    """Gives each adapter a uniform handle: the adapter itself plus a way to clean up."""

    def __init__(self, adapter):
        self.adapter = adapter


@pytest.fixture(params=["simulated", "http_stub"])
def harness(request):
    if request.param == "simulated":
        yield Harness(SimulatedPSP())
        return
    stub = StubPartner()
    url = stub.start()
    try:
        yield Harness(HttpPSPAdapter(url, timeout=2.0))
    finally:
        stub.stop()


def _create(h, local_id, **kw):
    return h.adapter.create_payment(local_id, **kw)


def test_c1_create_is_idempotent_on_local_id(harness):
    a = _create(harness, "pay_contract_1", outcome="success")
    b = _create(harness, "pay_contract_1", outcome="success")
    assert a == b and a


def test_c2_status_mapping(harness):
    ok = _create(harness, "pay_c2_ok", outcome="success")
    bad = _create(harness, "pay_c2_bad", outcome="debited_not_credited")
    pend = _create(harness, "pay_c2_pend", outcome="pending")
    assert harness.adapter.get_status(ok) == SUCCESS
    assert harness.adapter.get_status(bad) == FAILED
    assert harness.adapter.get_status(pend) == PENDING


def test_c3_reversal_completes_once_and_is_idempotent(harness):
    ref = _create(harness, "pay_c3", outcome="debited_not_credited", reversal_mode="ok")
    assert harness.adapter.request_reversal("rev-key-1", ref) == REVERSED
    assert harness.adapter.request_reversal("rev-key-1", ref) == REVERSED   # same key, same answer
    assert harness.adapter.get_status(ref) == REVERSED
    assert harness.adapter.request_reversal("rev-key-2", ref) == REVERSED   # new key, already reversed


def test_c4_accepted_but_incomplete_reversal_is_pending(harness):
    ref = _create(harness, "pay_c4", outcome="debited_not_credited", reversal_mode="never")
    assert harness.adapter.request_reversal("rev-key-4", ref) == PENDING
    assert harness.adapter.get_status(ref) == FAILED                        # not claimed as reversed


def test_c5_reversing_a_successful_payment_is_permanent(harness):
    ref = _create(harness, "pay_c5", outcome="success", reversal_mode="ok")
    with pytest.raises(PermanentPSPError):
        harness.adapter.request_reversal("rev-key-5", ref)


def test_c6_partner_failure_during_reversal_is_transient(harness):
    ref = _create(harness, "pay_c6", outcome="debited_not_credited", reversal_mode="fail")
    with pytest.raises(TransientPSPError):
        harness.adapter.request_reversal("rev-key-6", ref)


def test_c7_unknown_reference_is_permanent(harness):
    with pytest.raises(PermanentPSPError):
        harness.adapter.get_status("NO-SUCH-REF")
    with pytest.raises(PermanentPSPError):
        harness.adapter.request_reversal("rev-key-7", "NO-SUCH-REF")
