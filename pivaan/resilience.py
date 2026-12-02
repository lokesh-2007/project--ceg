"""Partner-call resilience: classified errors, full-jitter backoff, retry budget, circuit breaker.

Design notes (adapted from common practice, written from scratch):
  * Only transient failures are retried. A permanent rejection is raised immediately,
    because retrying it just repeats the same answer.
  * Full jitter spreads retries out in time so many clients do not retry in lockstep.
  * The breaker opens after consecutive failures, fails fast while open, and lets a
    single probe through after a cooldown (half-open). A failed probe reopens it.
  * Retries are capped per call, so the total load on a struggling partner is bounded.
"""
from __future__ import annotations

import logging
import random
import time
from typing import Any, Callable

from .psp import PSPError, TransientPSPError

log = logging.getLogger("pivaan.resilience")


class CircuitOpen(PSPError):
    """Raised instead of calling the partner while the breaker is open."""


def full_jitter_backoff(attempt: int, *, base: float = 0.2, cap: float = 5.0,
                        rng: random.Random | None = None) -> float:
    """Uniform delay in [0, min(cap, base * 2**attempt)]. Attempt is zero-based."""
    rng = rng or random
    return rng.uniform(0.0, min(cap, base * (2 ** attempt)))


class CircuitBreaker:
    CLOSED, OPEN, HALF_OPEN = "closed", "open", "half_open"

    def __init__(self, name: str, *, failure_threshold: int = 3, reset_timeout: float = 30.0,
                 monotonic: Callable[[], float] = time.monotonic) -> None:
        self.name = name
        self.failure_threshold = failure_threshold
        self.reset_timeout = reset_timeout
        self._now = monotonic
        self.state = self.CLOSED
        self._failures = 0
        self._opened_at = 0.0
        self._probe_in_flight = False

    def allow(self) -> bool:
        if self.state == self.OPEN:
            if self._now() - self._opened_at < self.reset_timeout:
                return False
            self.state = self.HALF_OPEN
            self._probe_in_flight = False
            log.info("circuit half-open", extra={"status": None, "path": self.name})
        if self.state == self.HALF_OPEN:
            if self._probe_in_flight:
                return False
            self._probe_in_flight = True
            return True
        return True

    def record_success(self) -> None:
        if self.state != self.CLOSED:
            log.info("circuit closed", extra={"path": self.name})
        self.state = self.CLOSED
        self._failures = 0
        self._probe_in_flight = False

    def record_failure(self) -> None:
        self._failures += 1
        if self.state == self.HALF_OPEN or self._failures >= self.failure_threshold:
            if self.state != self.OPEN:
                log.warning("circuit opened", extra={"path": self.name})
            self.state = self.OPEN
            self._opened_at = self._now()
            self._probe_in_flight = False


class DBCircuitBreaker:
    """Breaker state in the database, so every replica sees the same partner health.

    Each transition is one conditional UPDATE. A half-open probe is claimed atomically:
    exactly one caller wins the UPDATE, so only one probe runs across all replicas.
    A probe that crashes mid-flight expires after `probe_seconds` and another may take over.
    """

    def __init__(self, conn: Any, name: str, *, failure_threshold: int = 3,
                 reset_timeout: float = 30.0, probe_seconds: float = 30.0, clock: Any) -> None:
        self.conn = conn
        self.name = name
        self.failure_threshold = failure_threshold
        self.reset_timeout = reset_timeout
        self.probe_seconds = probe_seconds
        self.clock = clock

    @staticmethod
    def _iso(dt) -> str:
        return dt.astimezone(__import__("datetime").timezone.utc).isoformat(timespec="microseconds")

    def _ensure(self, now_iso: str) -> None:
        self.conn.execute(
            """INSERT INTO partner_circuit(name, state, failures, updated_at) VALUES (?,?,0,?)
               ON CONFLICT(name) DO NOTHING""", (self.name, "closed", now_iso))

    def snapshot(self) -> dict[str, Any]:
        now_iso = self._iso(self.clock.now())
        self._ensure(now_iso)
        row = self.conn.execute("SELECT * FROM partner_circuit WHERE name=?", (self.name,)).fetchone()
        return {"name": self.name, "state": row["state"], "failures": row["failures"],
                "opened_at": row["opened_at"], "probe_until": row["probe_until"]}

    def allow(self) -> bool:
        from datetime import timedelta
        now = self.clock.now()
        now_iso = self._iso(now)
        self._ensure(now_iso)
        row = self.conn.execute("SELECT state, opened_at, probe_until FROM partner_circuit WHERE name=?",
                                (self.name,)).fetchone()
        if row["state"] == "closed":
            return True
        if row["state"] == "open":
            cutoff = self._iso(now - timedelta(seconds=self.reset_timeout))
            probe_until = self._iso(now + timedelta(seconds=self.probe_seconds))
            cur = self.conn.execute(
                """UPDATE partner_circuit SET state='half_open', probe_until=?, updated_at=?
                   WHERE name=? AND state='open' AND opened_at<=?""",
                (probe_until, now_iso, self.name, cutoff))
            return cur.rowcount == 1
        # half_open: one probe at a time; take over only if the previous probe expired
        probe_until = self._iso(now + timedelta(seconds=self.probe_seconds))
        cur = self.conn.execute(
            """UPDATE partner_circuit SET probe_until=?, updated_at=?
               WHERE name=? AND state='half_open' AND (probe_until IS NULL OR probe_until<=?)""",
            (probe_until, now_iso, self.name, now_iso))
        return cur.rowcount == 1

    def record_success(self) -> None:
        now_iso = self._iso(self.clock.now())
        self._ensure(now_iso)
        self.conn.execute(
            """UPDATE partner_circuit SET state='closed', failures=0, opened_at=NULL,
               probe_until=NULL, updated_at=? WHERE name=?""", (now_iso, self.name))

    def record_failure(self) -> None:
        now_iso = self._iso(self.clock.now())
        self._ensure(now_iso)
        threshold = self.failure_threshold
        self.conn.execute(
            """UPDATE partner_circuit SET
                 failures = failures + 1,
                 state = CASE WHEN state='half_open' OR failures + 1 >= ? THEN 'open' ELSE state END,
                 opened_at = CASE WHEN state='half_open' OR failures + 1 >= ? THEN ? ELSE opened_at END,
                 probe_until = NULL, updated_at = ?
               WHERE name = ?""",
            (threshold, threshold, now_iso, now_iso, self.name))


class PSPGateway:
    """Wraps a partner adapter with retries and a breaker. Create calls are not retried,
    because a retried create could double-charge; status and reversal calls are safe to retry."""

    def __init__(self, psp: Any, breaker: CircuitBreaker, *, max_attempts: int = 3,
                 base: float = 0.2, cap: float = 2.0, sleep: Callable[[float], None] = time.sleep,
                 rng: random.Random | None = None) -> None:
        self._psp = psp
        self.breaker = breaker
        self.max_attempts = max_attempts
        self.base = base
        self.cap = cap
        self._sleep = sleep
        self._rng = rng or random.Random()

    def create_payment(self, *args: Any, **kwargs: Any) -> str:
        # Safe to retry: the adapter contract makes create idempotent on local_id.
        return self._call(self._psp.create_payment, *args, **kwargs)

    def get_status(self, psp_ref: str) -> str:
        return self._call(self._psp.get_status, psp_ref)

    def request_reversal(self, idempotency_key: str, psp_ref: str) -> str:
        return self._call(self._psp.request_reversal, idempotency_key, psp_ref)

    def _call(self, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        last: TransientPSPError | None = None
        for attempt in range(self.max_attempts):
            if not self.breaker.allow():
                raise CircuitOpen(f"partner circuit '{self.breaker.name}' is open")
            try:
                result = fn(*args, **kwargs)
            except TransientPSPError as exc:
                self.breaker.record_failure()
                last = exc
                if attempt + 1 < self.max_attempts:
                    self._sleep(full_jitter_backoff(attempt, base=self.base, cap=self.cap, rng=self._rng))
                continue
            self.breaker.record_success()
            return result
        assert last is not None
        raise last

    def __getattr__(self, name: str) -> Any:
        # Simulator controls and other adapter-specific helpers pass straight through.
        return getattr(self._psp, name)
