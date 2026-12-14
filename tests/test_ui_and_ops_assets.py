import re
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from pivaan import auth
from tests.test_hardening import client_for
from tests.conftest import make_payment

STATIC = Path(__file__).resolve().parents[1] / "pivaan" / "static"
ROOT = Path(__file__).resolve().parents[1]


def test_consoles_and_assets_are_served(tmp_path):
    _, client = client_for(tmp_path)
    assert client.get("/", follow_redirects=False).status_code in (302, 307)
    assert "Operations console" in client.get("/ops").text
    assert "Payment status for your business" in client.get("/merchant").text
    assert client.get("/static/common.js").status_code == 200
    assert client.get("/static/app.css").status_code == 200


def test_no_inline_script_or_handlers_so_the_strict_policy_holds():
    for f in list(STATIC.glob("*.html")) + list(STATIC.glob("*.js")):
        text = f.read_text()
        assert "onclick=" not in text and "onchange=" not in text, f.name
        if f.suffix == ".html":
            assert not re.search(r"<script(?![^>]*\bsrc=)", text), f"inline script in {f.name}"
            assert not re.search(r"<style", text), f"inline style in {f.name}"


def test_policy_header_forbids_inline_code(tmp_path):
    _, client = client_for(tmp_path)
    csp = client.get("/ops").headers["Content-Security-Policy"]
    assert "unsafe-inline" not in csp
    assert "script-src 'self'" in csp


def test_merchant_view_hides_internal_detail(tmp_path):
    app, client = client_for(tmp_path)
    conn = app.state.service.conn
    merchant = auth.create_key(conn, name="m", role="merchant", merchant_id="shop-z")
    r = client.post("/api/payments", headers={"X-API-Key": merchant}, json={
        "idem_key": "view-test-0001", "payer_vpa": "v@upi", "merchant_id": "x",
        "amount_paise": 700, "kind": "MERCHANT", "sim_outcome": "success"})
    case_id = r.json()["case_id"]
    client.post(f"/api/cases/{case_id}/tick", headers={"X-API-Key": merchant})
    view = client.get(f"/api/cases/{case_id}", headers={"X-API-Key": merchant}).json()
    for hidden in ["decisions", "actions", "events", "complaint", "state", "merchant_id", "compensation_paise"]:
        assert hidden not in view, hidden
    assert view["customer"]["label"] == "Completed"
    listing = client.get("/api/cases", headers={"X-API-Key": merchant}).json()["cases"][0]
    assert "state" not in listing and listing["customer_status"] == "Completed"


def test_alert_rules_are_valid_and_reference_real_metrics(tmp_path):
    rules = yaml.safe_load((ROOT / "ops" / "alerts.yml").read_text())
    alerts = [r for g in rules["groups"] for r in g["rules"]]
    assert len(alerts) >= 8
    for a in alerts:
        assert {"alert", "expr", "for", "labels", "annotations"} <= set(a), a.get("alert")
        assert a["labels"]["severity"] in {"page", "warn"}
        assert a["annotations"]["runbook"].startswith("docs/RUNBOOK.md#")
    _, client = client_for(tmp_path)
    ops = auth.create_key(client.app.state.service.conn, name="ops", role="ops")
    exported = client.get("/api/metrics", headers={"X-API-Key": ops}).text
    names = set(re.findall(r"^(pivaan_[a-z_]+)", exported, re.M))
    for a in alerts:
        used = set(re.findall(r"(pivaan_[a-z_]+)", a["expr"]))
        assert used <= names, f"{a['alert']} uses metrics not exported: {used - names}"


def test_runbook_anchors_referenced_by_alerts_exist():
    runbook = (ROOT / "docs" / "RUNBOOK.md").read_text()
    anchors = {re.sub(r"[^a-z0-9- ]", "", h.lower()).strip().replace(" ", "-")
               for h in re.findall(r"^#{2,3} (.+)$", runbook, re.M)}
    rules = yaml.safe_load((ROOT / "ops" / "alerts.yml").read_text())
    for g in rules["groups"]:
        for r in g["rules"]:
            target = r["annotations"]["runbook"].split("#", 1)[1]
            assert any(a.startswith(target.split("-")[0]) for a in anchors), target


def test_preflight_refuses_non_production_and_missing_signoffs(tmp_path, monkeypatch):
    import importlib.util, sys
    spec = importlib.util.spec_from_file_location("preflight", ROOT / "scripts" / "preflight.py")
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    monkeypatch.setenv("PIVAAN_ENV", "development")
    monkeypatch.setenv("PIVAAN_DATABASE_URL", str(tmp_path / "pf.db"))
    assert mod.main() == 1
    monkeypatch.setenv("PIVAAN_ENV", "production")
    monkeypatch.setenv("PIVAAN_SIMULATOR", "0")
    monkeypatch.setenv("PIVAAN_CLOCK", "system")
    monkeypatch.setenv("PIVAAN_TOKEN_SECRET", "a" * 40)
    monkeypatch.setenv("PIVAAN_WEBHOOK_SECRET", "b" * 40)
    monkeypatch.setenv("PIVAAN_DATABASE_URL", "postgresql://u:p@localhost/x")
    monkeypatch.delenv("PIVAAN_PARTNER_ADAPTER", raising=False)
    monkeypatch.delenv("PIVAAN_LEGAL_SIGNOFF", raising=False)
    assert mod.main() == 1       # no adapter, no sign-off: must refuse
