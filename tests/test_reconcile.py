from datetime import datetime

import pytest

from pivaan.clock import IST
from pivaan.reconcile import (AMOUNT_MISMATCH, CREDITED_BUT_OPEN, FAILED_BUT_SUCCESS, MATCHED,
                              MISSING_FROM_SETTLEMENT, UNKNOWN_TO_LEDGER, SettlementFormatError,
                              get_run, parse_settlement_csv, reconcile)
from tests.conftest import make_payment

NOW = datetime(2026, 11, 28, 9, 0, tzinfo=IST)


def psp_ref(svc, payment_id):
    return svc._payment_row(payment_id)["psp_ref"]


def test_parse_accepts_valid_csv():
    rows = parse_settlement_csv("psp_ref,amount_paise,status,settled_on\nA1,4000,credited,2026-11-27\n")
    assert rows[0].status == "CREDITED" and rows[0].amount_paise == 4000


@pytest.mark.parametrize("bad", [
    "psp_ref,amount_paise,status\nA1,4000,CREDITED\n",                       # missing column
    "psp_ref,amount_paise,status,settled_on\nA1,4000,MAYBE,2026-11-27\n",    # bad status
    "psp_ref,amount_paise,status,settled_on\nA1,-5,CREDITED,2026-11-27\n",   # bad amount
    "psp_ref,amount_paise,status,settled_on\nA1,4000,CREDITED,27/11/2026\n", # bad date
])
def test_parse_rejects_bad_files_with_line_numbers(bad):
    with pytest.raises(SettlementFormatError):
        parse_settlement_csv(bad)


def test_matching_and_mismatches_are_reported(svc):
    ok = make_payment(svc, n=1, outcome="success", merchant="a", amount=1000)
    svc.tick(ok["case_id"])
    open_case = make_payment(svc, n=2, outcome="pending", merchant="b", amount=2000)
    wrong_amt = make_payment(svc, n=3, outcome="success", merchant="c", amount=3000)
    svc.tick(wrong_amt["case_id"])

    csv_text = "\n".join([
        "psp_ref,amount_paise,status,settled_on",
        f"{psp_ref(svc, ok['payment_id'])},1000,CREDITED,2026-11-27",
        f"{psp_ref(svc, open_case['payment_id'])},2000,CREDITED,2026-11-27",
        f"{psp_ref(svc, wrong_amt['payment_id'])},3500,CREDITED,2026-11-27",
        "SIMUNKNOWN01,500,CREDITED,2026-11-27",
    ])
    report = reconcile(svc.conn, parse_settlement_csv(csv_text), psp_status=svc.psp.get_status,
                       actor="ops-test", now=NOW)
    c = report["counts"]
    assert c[MATCHED] == 1
    assert c[CREDITED_BUT_OPEN] == 1
    assert c[AMOUNT_MISMATCH] == 1
    assert c[UNKNOWN_TO_LEDGER] == 1
    assert report["actor"] == "ops-test"


def test_failed_in_settlement_but_success_in_ledger_is_flagged(svc):
    p = make_payment(svc, n=4, outcome="success", merchant="d", amount=900)
    svc.tick(p["case_id"])
    csv_text = f"psp_ref,amount_paise,status,settled_on\n{psp_ref(svc, p['payment_id'])},900,FAILED,2026-11-27\n"
    report = reconcile(svc.conn, parse_settlement_csv(csv_text), psp_status=svc.psp.get_status,
                       actor="ops", now=NOW)
    assert report["counts"][FAILED_BUT_SUCCESS] == 1


def test_partner_success_missing_from_file_is_flagged(svc):
    make_payment(svc, n=5, outcome="success", merchant="e", amount=700)
    csv_text = "psp_ref,amount_paise,status,settled_on\nNOT-IN-FILE,1,CREDITED,2026-11-27\n"
    report = reconcile(svc.conn, parse_settlement_csv(csv_text), psp_status=svc.psp.get_status,
                       actor="ops", now=NOW)
    assert report["counts"][MISSING_FROM_SETTLEMENT] == 1


def test_run_is_stored_and_retrievable_and_audited(svc):
    report = reconcile(svc.conn, [], psp_status=svc.psp.get_status, actor="ops", now=NOW)
    stored = get_run(svc.conn, report["run_id"])
    assert stored["run_id"] == report["run_id"]
    assert svc.verify_audit()["ok"] is True
