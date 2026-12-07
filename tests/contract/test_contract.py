"""Partner adapter contract (A1). Every adapter must pass these cases.

Run against SimulatedPSP and against HTTPPartnerAdapter talking to the local stub partner.
Partner sandboxes are added to ADAPTERS when available; any deviation is recorded as a
partner-specific mapping in the adapter, never as a change to this contract.
"""
import pytest

from pivaan.adapters.http_psp import HTTPPartnerAdapter
from pivaan.adapters.stub_partner import StubPartner
from pivaan.psp import (FAILED, PENDING, REVERSED, SUCCESS, PermanentPSPError,
                        SimulatedPSP, TransientPSPError)


def _stub_adapter():
    stub = StubPartner()
    server = stub.serve()
    host, port = server.server_address
    adapter = HTTPPartnerAdapter(f"http://{host}:{port}", timeout=0.3, send_simulator_hints=True, allow_private=True)
    return adapter, stub, server


def make_adapters():
    """Fresh adapters for each contract run. Returns (name, adapter, stub_or_None, closer)."""
    out = [("simulated", SimulatedPSP(), None, lambda: None)]
    adapter, stub, server = _stub_adapter()
    out.append(("stub-http", adapter, stub, server.shutdown))
    return out


def for_each(check):
    """Run one contract check against every adapter, closing servers afterwards."""
    for name, adapter, stub, close in make_adapters():
        try:
            check(name, adapter, stub)
        except AssertionError as exc:
            raise AssertionError(f"[{name}] {exc}") from exc
        finally:
            close()


def test_create_is_idempotent_on_local_id():
    def check(name, a, stub):
        first = a.create_payment("local-1", outcome="success")
        again = a.create_payment("local-1", outcome="success")
        assert first == again, "retrying create must return the original reference"
    for_each(check)


def test_distinct_local_ids_get_distinct_references():
    def check(name, a, stub):
        assert a.create_payment("local-a") != a.create_payment("local-b")
    for_each(check)


def test_success_maps_to_success_status():
    def check(name, a, stub):
        ref = a.create_payment("local-s", outcome="success")
        assert a.get_status(ref) == SUCCESS
    for_each(check)


def test_pending_maps_to_pending_status():
    def check(name, a, stub):
        ref = a.create_payment("local-p", outcome="pending")
        assert a.get_status(ref) == PENDING
    for_each(check)


def test_debited_not_credited_maps_to_failed():
    def check(name, a, stub):
        ref = a.create_payment("local-f", outcome="debited_not_credited")
        assert a.get_status(ref) == FAILED
    for_each(check)


def test_reversal_succeeds_and_is_idempotent_on_key():
    def check(name, a, stub):
        ref = a.create_payment("local-r", outcome="debited_not_credited", reversal_mode="ok")
        assert a.request_reversal("rev-key-1", ref) == REVERSED
        assert a.request_reversal("rev-key-1", ref) == REVERSED
        assert a.get_status(ref) == REVERSED
    for_each(check)


def test_reversal_of_a_successful_payment_is_permanent():
    def check(name, a, stub):
        ref = a.create_payment("local-nr", outcome="success")
        with pytest.raises(PermanentPSPError):
            a.request_reversal("rev-key-2", ref)
    for_each(check)


def test_unknown_reference_is_permanent():
    def check(name, a, stub):
        with pytest.raises(PermanentPSPError):
            a.get_status("NO-SUCH-REF-123")
    for_each(check)


def test_pending_reversal_is_reported_as_pending():
    def check(name, a, stub):
        ref = a.create_payment("local-never", outcome="debited_not_credited", reversal_mode="never")
        assert a.request_reversal("rev-key-3", ref) == PENDING
    for_each(check)


def test_transient_failure_is_classified_transient():
    """Stub only. SimulatedPSP's transient fault is covered by chaos scenarios."""
    adapter, stub, server = _stub_adapter()
    try:
        ref = adapter.create_payment("local-t", outcome="debited_not_credited", reversal_mode="fail")
        with pytest.raises(TransientPSPError):
            adapter.request_reversal("rev-key-t", ref)
        stub.http_500_next = 1
        with pytest.raises(TransientPSPError):
            adapter.get_status(ref)
    finally:
        server.shutdown()
