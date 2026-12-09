"""Observability invariants (2.5): exported metrics, alert rules and runbook stay in step."""
import re
from pathlib import Path

import yaml

from pivaan import metrics
from tests.conftest import make_payment

ROOT = Path(__file__).resolve().parent.parent
SAMPLE = {"cases_by_state": {"PENDING": 2, "CLOSED": 1}, "cases_open": 2, "intents_unconfirmed": 0,
          "webhooks_by_result": {"applied": 3, "conflict": 1}, "automation_paused": 0,
          "invariant_violations": 0, "circuit_open": 0, "compensation_owed_paise": 500, "findings_open": 1, "reversals_in_flight": 0}
SAMPLE_LINE = re.compile(r'^[a-z_]+(\{[a-z_]+="[^"\n]*"\})? -?[0-9]+(\.[0-9]+)?$')


def test_every_sample_line_is_valid_prometheus_text():
    for line in metrics.render(SAMPLE).splitlines():
        if line.startswith("# TYPE "):
            assert len(line.split()) == 4, line
        else:
            assert SAMPLE_LINE.match(line), line


def test_render_exports_the_two_gauges_missing_before_2_5():
    out = metrics.render(SAMPLE)
    assert "pivaan_compensation_owed_paise 500" in out
    assert "pivaan_findings_open 1" in out


def test_label_values_are_escaped():
    out = metrics.render({**SAMPLE, "webhooks_by_result": {'bad"\\\nlabel': 1}})
    assert 'result="bad\\"\\\\\\nlabel"' in out


def test_alert_rules_reference_only_exported_metrics():
    rules = yaml.safe_load((ROOT / "ops/alerts.yml").read_text())["groups"][0]["rules"]
    for rule in rules:
        assert {"alert", "expr", "labels", "annotations"} <= set(rule), rule["alert"]
        assert rule["labels"]["severity"] in {"page", "ticket"}, rule["alert"]
        for name in re.findall(r"pivaan_[a-z_]+", rule["expr"]):
            assert name in metrics.EXPORTED_NAMES, f"{rule['alert']} uses unexported {name}"


def test_runbook_section_10_metrics_are_exported():
    text = (ROOT / "docs/RUNBOOK.md").read_text()
    section = text.split("## 10. Monitoring")[1].split("## 11.")[0]
    for name in set(re.findall(r"pivaan_[a-z_]+", section)):
        assert name in metrics.EXPORTED_NAMES, f"runbook names unexported {name}"


def test_every_exported_metric_is_documented_or_alerted():
    rules = yaml.safe_load((ROOT / "ops/alerts.yml").read_text())["groups"][0]["rules"]
    alerted = {n for r in rules for n in re.findall(r"pivaan_[a-z_]+", r["expr"])}
    runbook = (ROOT / "docs/RUNBOOK.md").read_text()
    for name in metrics.EXPORTED_NAMES:
        assert name in alerted or name in runbook, f"{name} is exported but neither alerted nor documented"


def test_real_service_metrics_render(svc):
    make_payment(svc, n=950, outcome="pending")
    out = metrics.render(svc.metrics())
    assert "pivaan_cases_open 1" in out
    assert "pivaan_findings_open 0" in out


def test_audit_rows_never_store_secrets_or_payer_addresses(database_url):
    from pivaan import audit
    from pivaan.db import connect
    conn = connect(database_url)
    audit.append(conn, "action.failed", {"error": "partner rejected pvk_AbCdEf0123456789XyZ for ravi@upi",
                                         "amount_paise": 123456789012, "count": 3}, "2026-12-07T10:00:00+05:30")
    row = conn.execute("SELECT payload FROM audit").fetchone()["payload"]
    assert "AbCdEf0123456789" not in row and "ravi@upi" not in row
    assert '"amount_paise":123456789012' in row and '"count":3' in row
    assert audit.verify(conn)["ok"] is True
