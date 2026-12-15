import pytest

from pivaan.config import ConfigError, load_settings

GOOD_SECRET = "x" * 40
PROD = {
    "PIVAAN_ENV": "production",
    "PIVAAN_SIMULATOR": "0",
    "PIVAAN_TOKEN_SECRET": GOOD_SECRET,
    "PIVAAN_DATABASE_URL": "postgresql://user:pw@db/pivaan",
    "PIVAAN_WEBHOOK_SECRET": "w" * 40,
}


def test_development_defaults_are_permissive():
    s = load_settings({})
    assert s.env == "development" and s.simulator is True


def test_valid_production_config_loads():
    assert load_settings(PROD).is_production


@pytest.mark.parametrize("override", [
    {"PIVAAN_SIMULATOR": "1"},
    {"PIVAAN_TOKEN_SECRET": "dev-only-change-me"},
    {"PIVAAN_TOKEN_SECRET": "short"},
    {"PIVAAN_DATABASE_URL": "pivaan.db"},
])
def test_production_refuses_unsafe_settings(override):
    with pytest.raises(ConfigError):
        load_settings({**PROD, **override})


def test_production_must_use_the_real_clock():
    with pytest.raises(ConfigError):
        load_settings({**PROD, "PIVAAN_CLOCK": "manual"})
    assert load_settings({**PROD, "PIVAAN_CLOCK": "system"}).clock == "system"


def test_unknown_environment_rejected():
    with pytest.raises(ConfigError):
        load_settings({"PIVAAN_ENV": "staging"})


def test_production_refuses_to_start_without_a_partner_adapter(tmp_path):
    from pivaan.api import create_app
    from pivaan.config import ConfigError, Settings
    settings = Settings(env="production", database_url=f"sqlite:///{tmp_path}/x.db", simulator=False,
                        sweep_seconds=0, token_secret="x" * 40, stuck_after_seconds=120,
                        merchant_reversal_cap=50, breaker_failures=3, breaker_reset_seconds=30,
                        webhook_secret="w" * 40, log_level="INFO")
    with pytest.raises(ConfigError):
        create_app(settings, db_path=str(tmp_path / "x.db"))


def test_production_requires_a_strong_webhook_secret():
    with pytest.raises(ConfigError):
        load_settings({**PROD, "PIVAAN_WEBHOOK_SECRET": "short"})
    assert load_settings({**PROD, "PIVAAN_WEBHOOK_SECRET": "y" * 40}).webhook_secret == "y" * 40


def test_production_config_defaults_to_real_clock_when_not_set():
    s = load_settings({k: v for k, v in PROD.items() if k != "PIVAAN_CLOCK"})
    assert s.clock == "system"


def test_rate_limit_and_body_limits_are_validated():
    with pytest.raises(ConfigError):
        load_settings({"PIVAAN_RATE_LIMIT_PER_MINUTE": "0"})
    assert load_settings({"PIVAAN_RATE_LIMIT_PER_MINUTE": "30"}).rate_limit_per_minute == 30


STAGING = {
    "PIVAAN_ENV": "staging",
    "PIVAAN_DATABASE_URL": "postgresql://user:pw@db/pivaan",
    "PIVAAN_TOKEN_SECRET": "s" * 40,
    "PIVAAN_WEBHOOK_SECRET": "t" * 40,
}


def test_staging_requires_postgres_and_strong_secrets():
    assert load_settings(STAGING).is_staging
    with pytest.raises(ConfigError):
        load_settings({**STAGING, "PIVAAN_DATABASE_URL": "pivaan.db"})
    with pytest.raises(ConfigError):
        load_settings({**STAGING, "PIVAAN_TOKEN_SECRET": "dev-only-change-me"})


def test_staging_may_use_the_simulator_and_defaults_to_real_time():
    s = load_settings(STAGING)
    assert s.simulator is True and s.clock == "system"


def test_staging_still_requires_the_real_clock():
    with pytest.raises(ConfigError):
        load_settings({**STAGING, "PIVAAN_CLOCK": "manual"})
