"""Configuration from environment variables, validated at startup.

Production refuses to start with the simulator enabled, a development secret,
or a short token secret. Failing early is cheaper than discovering this in an audit.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from collections.abc import Mapping

DEV_SECRET = "dev-only-change-me"
MIN_PROD_SECRET_LENGTH = 32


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
    clock: str = "manual"          # "system" (real time) or "manual" (simulated, demo only)
    retention_days: int = 365      # payer tokens on closed cases are redacted after this
    rate_limit_per_minute: int = 120
    max_body_bytes: int = 65_536
    partner_url: str = ""          # empty means no partner adapter is configured
    partner_api_key: str = ""
    partner_timeout_seconds: float = 5.0
    partner_allow_private: bool = False   # true only for local stubs; refused in production

    @property
    def is_production(self) -> bool:
        return self.env == "production"


def _flag(value: str) -> bool:
    return value.strip().lower() in {"1", "true", "yes", "on"}


def load_settings(environ: Mapping[str, str] | None = None) -> Settings:
    e = os.environ if environ is None else environ
    env = e.get("PIVAAN_ENV", "development").strip().lower()
    settings = Settings(
        env=env,
        database_url=e.get("PIVAAN_DATABASE_URL", e.get("PIVAAN_DB", "pivaan.db")),
        simulator=_flag(e.get("PIVAAN_SIMULATOR", "0" if env == "production" else "1")),
        sweep_seconds=int(e.get("PIVAAN_SWEEP_SECONDS", "30")),
        token_secret=e.get("PIVAAN_TOKEN_SECRET", DEV_SECRET),
        stuck_after_seconds=int(e.get("PIVAAN_STUCK_AFTER_SECONDS", "120")),
        merchant_reversal_cap=int(e.get("PIVAAN_MERCHANT_DAILY_REVERSAL_CAP", "50")),
        webhook_secret=e.get("PIVAAN_WEBHOOK_SECRET", DEV_SECRET),
        breaker_failures=int(e.get("PIVAAN_BREAKER_FAILURES", "3")),
        breaker_reset_seconds=float(e.get("PIVAAN_BREAKER_RESET_SECONDS", "30")),
        log_level=e.get("PIVAAN_LOG_LEVEL", "INFO").upper(),
        retention_days=int(e.get("PIVAAN_RETENTION_DAYS", "365")),
        rate_limit_per_minute=int(e.get("PIVAAN_RATE_LIMIT_PER_MINUTE", "120")),
        partner_url=e.get("PIVAAN_PARTNER_URL", "").strip(),
        partner_api_key=e.get("PIVAAN_PARTNER_API_KEY", ""),
        partner_timeout_seconds=float(e.get("PIVAAN_PARTNER_TIMEOUT_SECONDS", "5")),
        partner_allow_private=e.get("PIVAAN_PARTNER_ALLOW_PRIVATE", "0") == "1",
        clock=e.get("PIVAAN_CLOCK", "manual" if _flag(e.get("PIVAAN_SIMULATOR", "1")) else "system").lower(),
    )
    validate(settings)
    return settings


def validate(s: Settings) -> None:
    if s.env not in {"development", "production"}:
        raise ConfigError("PIVAAN_ENV must be 'development' or 'production'")
    if s.rate_limit_per_minute < 1 or s.max_body_bytes < 1024:
        raise ConfigError("rate limit must be >= 1 and body limit >= 1024 bytes")
    if s.retention_days < 1:
        raise ConfigError("retention must be at least 1 day")
    if s.clock not in {"system", "manual"}:
        raise ConfigError("PIVAAN_CLOCK must be 'system' or 'manual'")
    if s.breaker_failures < 1 or s.breaker_reset_seconds < 0:
        raise ConfigError("breaker failures must be >= 1 and reset seconds >= 0")
    if s.partner_url:
        if not s.partner_url.startswith(("http://", "https://")):
            raise ConfigError("PIVAAN_PARTNER_URL must start with http:// or https://")
        if not (0 < s.partner_timeout_seconds <= 60):
            raise ConfigError("PIVAAN_PARTNER_TIMEOUT_SECONDS must be between 0 and 60")
    if s.merchant_reversal_cap <= 0:
        raise ConfigError("merchant reversal cap must be positive")
    if s.sweep_seconds < 0 or s.stuck_after_seconds <= 0:
        raise ConfigError("sweep and stuck-after intervals must be positive")
    if not s.is_production:
        return
    problems = []
    if s.webhook_secret == DEV_SECRET or len(s.webhook_secret) < MIN_PROD_SECRET_LENGTH:
        problems.append(f"PIVAAN_WEBHOOK_SECRET must be set and at least {MIN_PROD_SECRET_LENGTH} characters")

    if s.simulator:
        problems.append("PIVAAN_SIMULATOR must be 0 in production")
    if s.clock != "system":
        problems.append("PIVAAN_CLOCK must be 'system' in production")
    if s.partner_url and not s.partner_url.startswith("https://"):
        problems.append("PIVAAN_PARTNER_URL must use https in production")
    if s.partner_url and not s.partner_api_key:
        problems.append("PIVAAN_PARTNER_API_KEY is required in production")
    if s.partner_allow_private:
        problems.append("PIVAAN_PARTNER_ALLOW_PRIVATE must be 0 in production")
    if s.token_secret == DEV_SECRET or len(s.token_secret) < MIN_PROD_SECRET_LENGTH:
        problems.append(f"PIVAAN_TOKEN_SECRET must be set and at least {MIN_PROD_SECRET_LENGTH} characters")
    if not s.database_url.startswith(("postgresql://", "postgres://")):
        problems.append("PIVAAN_DATABASE_URL must be a PostgreSQL URL in production")
    if problems:
        raise ConfigError("; ".join(problems))
