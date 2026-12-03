"""Stale-intent export: the columns ops needs, and nothing that identifies the payer."""
import csv
import io
from datetime import datetime, timedelta

from pivaan import reports
from pivaan.clock import IST
from pivaan.db import connect
from pivaan.psp import SimulatedPSP, TransientPSPError
from pivaan.resilience import DBCircuitBreaker
from pivaan.service import PivaanService
from tests.conftest import make_payment


class AlwaysDownPSP(SimulatedPSP):
    def create_payment(self, local_id, **kw):
        raise TransientPSPError("timeout waiting for partner reply")


def test_csv_has_fixed_columns_and_no_payer_identity():
    rows = [{"payment_id": "pay_1", "case_id": "case_1", "merchant_id": "chai-07",
             "amount_paise": 4000, "created_at": "2026-12-02T09:00:00+00:00", "age_minutes": 42,
             "payer_token": "SECRET-TOKEN", "status": "INTENT"}]
    text = reports.to_csv(rows)
    parsed = list(csv.DictReader(io.StringIO(text)))
    assert list(parsed[0].keys()) == reports.STALE_INTENT_COLUMNS
    assert parsed[0]["payment_id"] == "pay_1" and parsed[0]["age_minutes"] == "42"
    assert "SECRET-TOKEN" not in text


def test_report_lists_only_unconfirmed_intents_older_than_the_threshold(clock, database_url):
    conn = connect(database_url)
    svc = PivaanService(conn, AlwaysDownPSP(), clock,
                        breaker=DBCircuitBreaker(conn, "partner", failure_threshold=99,
                                                 reset_timeout=0, clock=clock),
                        gateway_sleep=lambda _s: None)
    intent = make_payment(svc, n=900, outcome="success")
    assert intent["status"] == "INTENT"
    assert reports.stale_intents(svc.conn, clock.now(), 900) == []          # too young
    clock.advance(16 * 60)
    rows = reports.stale_intents(svc.conn, clock.now(), 900)
    assert [r["payment_id"] for r in rows] == [intent["payment_id"]]
    assert rows[0]["age_minutes"] >= 15
    assert reports.to_csv(rows).count("\n") == 2                           # header + one row
