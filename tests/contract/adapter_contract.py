"""The contract every partner adapter must satisfy. Any adapter is run through these checks.

Use with a factory that returns a fresh adapter:
    run_contract(lambda: StubPartnerAdapter())
A new real adapter adds one line that calls run_contract with its own factory.
"""
import pytest

from pivaan.psp import (FAILED, PENDING, REVERSED, SUCCESS, PermanentPSPError, PSPError,
                        TransientPSPError)

STATUSES = {PENDING, SUCCESS, FAILED, REVERSED}


def run_contract(factory):
    def fresh_failed(adapter, local_id):
        ref = adapter.create_payment(local_id, outcome="debited_not_credited", reversal_mode="ok")
        return ref

    def test_create_is_idempotent_on_local_id():
        a = factory()
        first = a.create_payment("pay_contract_1", outcome="success")
        second = a.create_payment("pay_contract_1", outcome="success")
        assert first == second

    def test_status_is_one_of_the_known_values():
        a = factory()
        ref = a.create_payment("pay_contract_2", outcome="pending")
        assert a.get_status(ref) in STATUSES

    def test_unknown_reference_is_a_permanent_error():
        a = factory()
        with pytest.raises(PermanentPSPError):
            a.get_status("NO-SUCH-REF")

    def test_reversal_of_a_settled_payment_is_permanent_not_transient():
        a = factory()
        ref = a.create_payment("pay_contract_3", outcome="success")
        with pytest.raises(PermanentPSPError):
            a.request_reversal("rev:contract-3", ref)

    def test_reversal_is_idempotent_on_key():
        a = factory()
        ref = fresh_failed(a, "pay_contract_4")
        done = None
        for _ in range(3):
            try:
                done = a.request_reversal("rev:contract-4", ref)
                break
            except TransientPSPError:
                continue
        assert done == REVERSED
        assert a.request_reversal("rev:contract-4", ref) == REVERSED

    def test_transient_errors_are_marked_retryable():
        assert issubclass(TransientPSPError, PSPError)
        assert not issubclass(PermanentPSPError, TransientPSPError)

    return {name: fn for name, fn in locals().items() if name.startswith("test_")}
