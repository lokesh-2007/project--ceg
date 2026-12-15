"""Configuration from environment variables, validated at startup.

Environments
  development  local work. Simulator and manual clock allowed. Weak defaults allowed.
  staging      deployment for testing. No real money. PostgreSQL, strong secrets, real clock.
               The simulator may run so testers can drive flows.
  production   real money. PostgreSQL, strong secrets, real clock, no simulator, real partner adapter.
"""
from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass

DEV_SECRET = "dev-only-change-me"
MIN_SECRET_LENGTH = 32
ENVIRONMENTS = {"development", "staging", "production"}


class ConfigError(RuntimeError):
    pass


@dataclass(frozen=True)
class Settings:
    env: str
    database_url: str
    simulator: bool
    sweep_seconds: int
    token_secret: str
    stuck_after_seconds: int
    merchant_reversal_cap: int
    breaker_failures: int
    breaker_reset_seconds: float
    webhook_secret: str
    log_level: str
    clock: str = "manual"          # "system" (real time) or "manual" (simulated)
    retention_days: int = 365      # placeholder until compliance confirms
    rate_limit_per_minute: int = 120
    max_body_bytes: int = 65_536

    @property
    def is_production(self) -> bool:
        return self.env == "production"

    @property
    def is_staging(self) -> bool:
        return self.env == "staging"


def _flag(value: str) -> bool:
    return value.strip().lower() in {"1", "true", "yes", "on"}


def load_settings(environ: Mapping[str, str] | None = None) -> Settings:
    e = os.environ if environ is None else environ
    env = e.get("PIVAAN_ENV", "development").strip().lower()
    simulator_default = {"production": "0", "staging": "1"}.get(env, "1")
    simulator = _flag(e.get("PIVAAN_SIMULATOR", simulator_default))
    if env in ("production", "staging"):
        clock_default = "system"
    else:
        clock_default = "manual" if simulator else "system"
    settings = Settings(
        env=env,
        database_url=e.get("PIVAAN_DATABASE_URL", e.get("PIVAAN_DB", "pivaan.db")),
        simulator=simulator,
        sweep_seconds=int(e.get("PIVAAN_SWEEP_SECONDS", "30")),
        token_secret=e.get("PIVAAN_TOKEN_SECRET", DEV_SECRET),
        stuck_after_seconds=int(e.get("PIVAAN_STUCK_AFTER_SECONDS", "120")),
        merchant_reversal_cap=int(e.get("PIVAAN_MERCHANT_DAILY_REVERSAL_CAP", "50")),
        breaker_failures=int(e.get("PIVAAN_BREAKER_FAILURES", "3")),
        breaker_reset_seconds=float(e.get("PIVAAN_BREAKER_RESET_SECONDS", "30")),
        webhook_secret=e.get("PIVAAN_WEBHOOK_SECRET", DEV_SECRET),
        log_level=e.get("PIVAAN_LOG_LEVEL", "INFO").upper(),
        clock=e.get("PIVAAN_CLOCK", clock_default).strip().lower(),
        retention_days=int(e.get("PIVAAN_RETENTION_DAYS", "365")),
        rate_limit_per_minute=int(e.get("PIVAAN_RATE_LIMIT_PER_MINUTE", "120")),
        max_body_bytes=int(e.get("PIVAAN_MAX_BODY_BYTES", "65536")),
    )
    validate(settings)
    return settings


def validate(s: Settings) -> None:
    if s.env not in ENVIRONMENTS:
        raise ConfigError("PIVAAN_ENV must be 'development', 'staging' or 'production'")
    if s.clock not in {"system", "manual"}:
        raise ConfigError("PIVAAN_CLOCK must be 'system' or 'manual'")
    if s.sweep_seconds < 0 or s.stuck_after_seconds <= 0:
        raise ConfigError("sweep and stuck-after intervals must be positive (sweep may be 0 to disable)")
    if s.merchant_reversal_cap <= 0:
        raise ConfigError("merchant reversal cap must be positive")
    if s.breaker_failures < 1 or s.breaker_reset_seconds < 0:
        raise ConfigError("breaker failures must be >= 1 and reset seconds >= 0")
    if s.rate_limit_per_minute < 1 or s.max_body_bytes < 1024:
        raise ConfigError("rate limit must be >= 1 and body limit >= 1024 bytes")
    if s.retention_days < 1:
        raise ConfigError("retention must be at least 1 day")

    if s.env == "development":
        return

    # Staging and production share these rules.
    problems = []
    if not s.database_url.startswith(("postgresql://", "postgres://")):
        problems.append(f"PIVAAN_DATABASE_URL must be a PostgreSQL URL in {s.env}")
    if s.token_secret == DEV_SECRET or len(s.token_secret) < MIN_SECRET_LENGTH:
        problems.append(f"PIVAAN_TOKEN_SECRET must be set and at least {MIN_SECRET_LENGTH} characters")
    if s.webhook_secret == DEV_SECRET or len(s.webhook_secret) < MIN_SECRET_LENGTH:
        problems.append(f"PIVAAN_WEBHOOK_SECRET must be set and at least {MIN_SECRET_LENGTH} characters")
    if s.clock != "system":
        problems.append(f"PIVAAN_CLOCK must be 'system' in {s.env}")
    if s.is_production and s.simulator:
        problems.append("PIVAAN_SIMULATOR must be 0 in production")
    if problems:
        raise ConfigError("; ".join(problems))
