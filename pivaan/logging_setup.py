"""Structured JSON logs. Never log request bodies, API keys, or raw payer identifiers."""
from __future__ import annotations

import json
import logging
import re
import sys
from datetime import datetime, timezone

_EXTRA_FIELDS = ("request_id", "method", "path", "status", "duration_ms", "case_id", "actor",
                 "run_id", "rows", "version")


# Secrets and identifiers that must never reach logs, even inside exception text.
_REDACTIONS = [
    (re.compile(r"pvk_[A-Za-z0-9_\-]{16,}"), "[REDACTED_API_KEY]"),
    (re.compile(r"(?i)bearer\s+[A-Za-z0-9._\-]+"), "Bearer [REDACTED]"),
    (re.compile(r"(?i)(signature|idempotency-key|token|secret|password)(['\"]?\s*[:=]\s*['\"]?)[^\s'\",}]+"),
     r"\1\2[REDACTED]"),
    (re.compile(r"\b[\w.\-]{2,}@[a-z]{2,}\b"), "[REDACTED_VPA]"),          # UPI payer address
    (re.compile(r"\b\d{9,18}\b"), "[REDACTED_NUMBER]"),                      # account-like numbers
]


def redact(text: str) -> str:
    """Remove secrets and payer identifiers from a log string. Applied to every message and traceback."""
    for pattern, replacement in _REDACTIONS:
        text = pattern.sub(replacement, text)
    return text


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": redact(record.getMessage()),
        }
        for field in _EXTRA_FIELDS:
            if hasattr(record, field):
                payload[field] = getattr(record, field)
        if record.exc_info:
            payload["exc"] = redact(self.formatException(record.exc_info))
        return json.dumps(payload, default=str)


def configure_logging(level: str = "INFO") -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
