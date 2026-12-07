"""CI and deployment configuration invariants (2.6). Keeps the workflow and compose files from silently regressing."""
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


def _ci():
    return yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())


def _steps_text(job: dict) -> str:
    return "\n".join(str(step.get("run", "")) for step in job["steps"])


def test_ci_runs_chaos_before_merge():
    assert "scripts/chaos.py" in _steps_text(_ci()["jobs"]["test"])


def test_ci_runs_full_pytest_and_demo():
    text = _steps_text(_ci()["jobs"]["test"])
    assert "pytest -q" in text and "scripts/demo.py" in text


def test_ci_checks_alert_rules_with_pinned_promtool():
    text = _steps_text(_ci()["jobs"]["alerts"])
    assert "promtool" in text and "check rules" in text and "ops/alerts.yml" in text
    assert "prom/prometheus:v2." in text, "promtool image must be pinned to a version, not latest"


def test_ci_smoke_tests_the_compose_stack():
    text = _steps_text(_ci()["jobs"]["smoke"])
    assert "docker-compose.ci.yml" in text and "/api/health" in text and "down -v" in text


def test_every_job_has_a_timeout_or_is_short_lived():
    # Hung jobs waste runner time and hide failures. Every job must declare a bounded runtime.
    for name, job in _ci()["jobs"].items():
        assert "timeout-minutes" in job, f"job {name} has no timeout-minutes"


def test_ci_workflow_has_least_privilege():
    assert _ci()["permissions"] == {"contents": "read"}


def test_production_compose_fails_closed_without_partner_or_secrets():
    services = yaml.safe_load((ROOT / "docker-compose.yml").read_text())["services"]
    env = services["pivaan"]["environment"]
    for key in ("PIVAAN_WEBHOOK_SECRET", "PIVAAN_PARTNER_URL", "PIVAAN_PARTNER_API_KEY", "PIVAAN_TOKEN_SECRET"):
        assert key in env and ":?" in str(env[key]), f"{key} must be required (fail closed) in docker-compose.yml"
    assert env["PIVAAN_ENV"] == "production" and str(env["PIVAAN_SIMULATOR"]) == "0"


def test_ci_overlay_is_development_only_and_never_production():
    overlay = yaml.safe_load((ROOT / "docker-compose.ci.yml").read_text())["services"]["pivaan"]["environment"]
    assert overlay["PIVAAN_ENV"] == "development"
    assert overlay["PIVAAN_SIMULATOR"] == "1"
    assert overlay["PIVAAN_PARTNER_URL"] == ""


def test_dockerfile_defaults_to_production():
    text = (ROOT / "Dockerfile").read_text()
    assert "PIVAAN_ENV=production" in text and "PIVAAN_SIMULATOR=0" in text
