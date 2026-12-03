"""Operational thresholds are configurable, validated, and default to the policy values."""
import pytest

from pivaan import decision
from pivaan.config import ConfigError, load_settings
from pivaan.decision import DecisionContext, evaluate
from pivaan.rules import RETAP_WINDOW_SECONDS, RISK_MAX_PAYMENTS_IN_WINDOW, RISK_WINDOW_SECONDS


def _prod_env(**extra):
    env = {"PIVAAN_ENV": "production", "PIVAAN_SIMULATOR": "0",
           "PIVAAN_TOKEN_SECRET": "t" * 40, "PIVAAN_WEBHOOK_SECRET": "w" * 40,
           "PIVAAN_DATABASE_URL": "postgresql://pivaan:x@db:5432/pivaan"}
    env.update(extra)
    return env


def test_defaults_match_the_policy_constants():
    s = load_settings(_prod_env())
    assert s.retap_window_seconds == RETAP_WINDOW_SECONDS
    assert s.risk_window_seconds == RISK_WINDOW_SECONDS
    assert s.risk_max_payments == RISK_MAX_PAYMENTS_IN_WINDOW


def test_values_are_read_from_the_environment():
    s = load_settings(_prod_env(PIVAAN_RETAP_WINDOW_SECONDS="300", PIVAAN_RISK_WINDOW_SECONDS="900",
                                PIVAAN_RISK_MAX_PAYMENTS="8", PIVAAN_STUCK_AFTER_SECONDS="180",
                                PIVAAN_MERCHANT_DAILY_REVERSAL_CAP="75",
                                PIVAAN_BREAKER_FAILURES="4", PIVAAN_BREAKER_RESET_SECONDS="45"))
    assert (s.retap_window_seconds, s.risk_window_seconds, s.risk_max_payments) == (300, 900, 8)
    assert (s.stuck_after_seconds, s.merchant_reversal_cap) == (180, 75)
    assert (s.breaker_failures, s.breaker_reset_seconds) == (4, 45.0)


@pytest.mark.parametrize("key,value", [
    ("PIVAAN_RETAP_WINDOW_SECONDS", "0"),
    ("PIVAAN_RISK_WINDOW_SECONDS", "-5"),
    ("PIVAAN_RISK_MAX_PAYMENTS", "0"),
    ("PIVAAN_MERCHANT_DAILY_REVERSAL_CAP", "0"),
    ("PIVAAN_BREAKER_FAILURES", "0"),
])
def test_nonsense_values_refuse_to_start(key, value):
    with pytest.raises(ConfigError):
        load_settings(_prod_env(**{key: value}))


def _ctx(**overrides):
    base = dict(actor="system", paid_paise=4000, psp_status="FAILED", deadline_passed=False,
                approved=False, payer_recent_count=2)
    base.update(overrides)
    return DecisionContext(**base)


def test_risk_gate_uses_the_configured_limit():
    proposal = decision.Proposal(action="REQUEST_REVERSAL", confidence=0.95, reasons=())
    loose = evaluate(proposal, _ctx(risk_max_payments=5))
    strict = evaluate(proposal, _ctx(risk_max_payments=1))
    risk_loose = next(g for g in loose.gates if g.name == "risk")
    risk_strict = next(g for g in strict.gates if g.name == "risk")
    assert risk_loose.passed and not risk_loose.needs_approval
    assert risk_strict.needs_approval and not risk_strict.passed
