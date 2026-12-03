"""Out-of-order and contradictory partner events must not overwrite a stored terminal status (2.2)."""
import pytest

from pivaan import webhooks
from tests.conftest import make_payment


def ref_of(svc, payment):
    return svc._payment_row(payment["payment_id"])["psp_ref"]


def stored(svc, payment):
    return svc._payment_row(payment["payment_id"])["partner_status"]


def result_of(svc, event_id):
    return svc.conn.execute("SELECT result FROM webhook_events WHERE event_id=?",
                            (event_id,)).fetchone()["result"]


@pytest.mark.parametrize("current,incoming,expected", [
    (None, "SUCCESS", "apply"),
    ("PENDING", "FAILED", "apply"),
    ("FAILED", "REVERSED", "apply"),            # normal progress after a reversal
    ("SUCCESS", "SUCCESS", "apply"),            # same status again is harmless
    ("REVERSED", "FAILED", "out_of_order"),     # stale event arriving late
    ("REVERSED", "PENDING", "out_of_order"),
    ("SUCCESS", "PENDING", "out_of_order"),
    ("FAILED", "PENDING", "out_of_order"),
    ("SUCCESS", "FAILED", "conflict"),          # the two outcomes contradict each other
    ("SUCCESS", "REVERSED", "conflict"),
    ("FAILED", "SUCCESS", "conflict"),
    ("REVERSED", "SUCCESS", "conflict"),
])
def test_classification_table(current, incoming, expected):
    assert webhooks.classify_transition(current, incoming) == expected


def test_late_failed_cannot_overwrite_success(svc):
    p = make_payment(svc, n=900, outcome="pending")
    ref = ref_of(svc, p)
    assert svc.apply_partner_event("evt-s", ref, "SUCCESS")["applied"] is True
    late = svc.apply_partner_event("evt-late-fail", ref, "FAILED")
    assert late["applied"] is False and late["reason"] == "conflict"
    assert stored(svc, p) == "SUCCESS"
    assert result_of(svc, "evt-late-fail") == "conflict"
    assert svc.case_view(p["case_id"])["state"] == "CLOSED"
    assert svc.invariants()["violations"] == []


def test_late_failed_cannot_overwrite_reversed(svc):
    p = make_payment(svc, n=901, outcome="debited_not_credited")
    ref = ref_of(svc, p)
    svc.apply_partner_event("evt-f", ref, "FAILED")
    svc.apply_partner_event("evt-r", ref, "REVERSED")
    assert stored(svc, p) == "REVERSED"
    late = svc.apply_partner_event("evt-stale-f", ref, "FAILED")
    assert late["applied"] is False and late["reason"] == "out_of_order"
    assert stored(svc, p) == "REVERSED"


def test_stale_pending_cannot_downgrade_a_terminal_status(svc):
    p = make_payment(svc, n=902, outcome="pending")
    ref = ref_of(svc, p)
    svc.apply_partner_event("evt-ok", ref, "SUCCESS")
    late = svc.apply_partner_event("evt-stale-p", ref, "PENDING")
    assert late["applied"] is False and late["reason"] == "out_of_order"
    assert stored(svc, p) == "SUCCESS"


def test_rejected_events_are_audited_and_counted(svc):
    p = make_payment(svc, n=903, outcome="pending")
    ref = ref_of(svc, p)
    svc.apply_partner_event("evt-a", ref, "SUCCESS")
    svc.apply_partner_event("evt-b", ref, "FAILED")
    svc.apply_partner_event("evt-c", ref, "PENDING")
    by_result = svc.metrics()["webhooks_by_result"]
    assert by_result.get("conflict") == 1 and by_result.get("out_of_order") == 1
    payloads = " ".join(r["payload"] for r in svc.conn.execute("SELECT payload FROM audit").fetchall())
    assert '"type":"webhook.conflict"' in payloads and '"type":"webhook.out_of_order"' in payloads


def test_a_rejected_event_is_still_deduplicated(svc):
    p = make_payment(svc, n=904, outcome="pending")
    ref = ref_of(svc, p)
    svc.apply_partner_event("evt-1", ref, "SUCCESS")
    svc.apply_partner_event("evt-2", ref, "FAILED")
    again = svc.apply_partner_event("evt-2", ref, "FAILED")
    assert again == {"duplicate": True}


def test_events_arriving_in_the_right_order_still_work(svc):
    p = make_payment(svc, n=905, outcome="debited_not_credited")
    ref = ref_of(svc, p)
    assert svc.apply_partner_event("evt-x1", ref, "PENDING")["applied"] is True
    assert svc.apply_partner_event("evt-x2", ref, "FAILED")["applied"] is True
    assert svc.apply_partner_event("evt-x3", ref, "REVERSED")["applied"] is True
    assert svc.case_view(p["case_id"])["state"] == "CLOSED"


def test_reversed_arriving_before_failed_still_closes_the_case(svc):
    """2.2 fix: a REVERSED event can reach a case that has not yet seen FAILED. It must not stall in PENDING."""
    p = make_payment(svc, n=906, outcome="debited_not_credited")
    ref = ref_of(svc, p)
    svc.apply_partner_event("evt-early-r", ref, "REVERSED")
    assert svc.case_view(p["case_id"])["state"] == "CLOSED"
    assert svc.invariants()["violations"] == []
