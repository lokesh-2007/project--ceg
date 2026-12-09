"""Orchestration: payments, the case lifecycle, decisions, actions, leases, and safety.

Concurrency model
  * Each case is worked on under a time-limited lease (lease_owner, lease_until).
    Only the lease holder may tick a case. On PostgreSQL, batch claims use
    FOR UPDATE SKIP LOCKED, so several replicas never fight over the same rows.
  * A process-level lock serialises writes inside one process.
  * Each database step runs in its own short transaction. Partner calls run
    outside transactions, so a slow partner never holds the write lock.

Failure model
  * If the partner cannot be reached, a case's state is left unchanged. It is never guessed.
"""
from __future__ import annotations

import json
import logging
import os
import socket
import threading
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from . import audit, safety, webhooks
from .clock import Clock, ManualClock
from .errors import Conflict, Forbidden, InvalidTransition, NotFound, PivaanError
from .complaints import render_complaint
from .customer import customer_message
from .db import tx
from .decision import DecisionContext, Proposal, Verdict, evaluate, recommend
from .psp import PSPAdapter, PSPError
from .resilience import CircuitBreaker, PSPGateway
from .rules import (RETAP_WINDOW_SECONDS, RISK_WINDOW_SECONDS, STUCK_AFTER_SECONDS,
                    TRANSITIONS, CaseState as S, PaymentKind, delay_compensation_paise,
                    reversal_deadline)

log = logging.getLogger("pivaan.service")

LEASE_SECONDS = 60
SWEEP_BATCH = 50
DEFAULT_MERCHANT_REVERSAL_CAP = 50


def payer_token(vpa: str, secret: bytes) -> str:
    """Keyed token for a VPA. Raw VPAs are never stored."""
    import hashlib
    import hmac
    return hmac.new(secret, vpa.strip().lower().encode(), hashlib.sha256).hexdigest()[:24]


def _fingerprint(token: str, merchant_id: str, amount_paise: int, kind: str) -> str:
    """Identifies a request's business content so a reused idempotency key can be detected."""
    import hashlib
    return hashlib.sha256(f"{token}|{merchant_id}|{amount_paise}|{kind}".encode()).hexdigest()


def _iso(dt: datetime) -> str:
    # Fixed-width microseconds keep string comparisons in SQL correct.
    return dt.astimezone(timezone.utc).isoformat(timespec="microseconds")


def _parse(s: str) -> datetime:
    return datetime.fromisoformat(s)


ACTION_KEYS = {"REQUEST_REVERSAL": "rev:{}", "ESCALATE": "esc:{}"}


class PivaanService:
    def __init__(self, conn: Any, psp: PSPAdapter, clock: Clock,
                 stuck_after_seconds: int = STUCK_AFTER_SECONDS,
                 token_secret: str = "dev-only-change-me", *,
                 merchant_reversal_cap: int = DEFAULT_MERCHANT_REVERSAL_CAP,
                 breaker: CircuitBreaker | None = None,
                 gateway_sleep=None) -> None:
        self.conn = conn
        self.clock = clock
        self.stuck_after = stuck_after_seconds
        self.merchant_reversal_cap = merchant_reversal_cap
        self._token_secret = token_secret.encode("utf-8")
        self._lock = threading.RLock()
        self._owner = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:6]}"
        gateway_kwargs = {"sleep": gateway_sleep} if gateway_sleep else {}
        self.psp = PSPGateway(psp, breaker or CircuitBreaker("partner"), **gateway_kwargs)

    @property
    def owner(self) -> str:
        return self._owner

    # ------------------------------------------------------------------ payments
    def create_payment(self, *, idem_key: str, payer_vpa: str, merchant_id: str,
                       amount_paise: int, kind: str, sim_outcome: str = "success",
                       sim_reversal_mode: str = "ok") -> dict[str, Any]:
        if amount_paise <= 0:
            raise PivaanError("amount must be positive")
        payment_kind = PaymentKind(kind)
        with self._lock:
            now = self.clock.now()
            token = payer_token(payer_vpa, self._token_secret)
            fingerprint = _fingerprint(token, merchant_id, amount_paise, payment_kind.value)
            existing = self.conn.execute(
                "SELECT id, request_hash FROM payments WHERE idem_key=?", (idem_key,)).fetchone()
            if existing:
                if existing["request_hash"] != fingerprint:
                    # Same key, different request: refuse rather than silently return the old one.
                    raise Conflict("idempotency key was already used for a different payment")
                return {"duplicate": True, "payment_id": existing["id"],
                        "case_id": self._case_id_for_payment(existing["id"])}
            guard = self.conn.execute(
                """SELECT c.id AS case_id FROM payments p JOIN cases c ON c.payment_id = p.id
                   WHERE p.payer_token=? AND p.merchant_id=? AND p.amount_paise=?
                     AND p.created_at>=? AND c.state!=?""",
                (token, merchant_id, amount_paise,
                 _iso(now - timedelta(seconds=RETAP_WINDOW_SECONDS)), S.CLOSED.value),
            ).fetchone()
            if guard:
                raise Conflict(f"retap blocked: open case {guard['case_id']} exists for "
                               "the same payer, merchant and amount")

            payment_id = "pay_" + uuid.uuid4().hex[:12]
            case_id = "case_" + uuid.uuid4().hex[:12]
            deadline = reversal_deadline(now, payment_kind)
            params = json.dumps({"outcome": sim_outcome, "reversal_mode": sim_reversal_mode})
            # 1. Record intent first. If we crash after this, recovery finds the intent and
            #    retries the partner call; the partner's create is idempotent on payment_id.
            with tx(self.conn):
                self.conn.execute(
                    """INSERT INTO payments(id, idem_key, payer_token, merchant_id,
                       amount_paise, kind, psp_ref, created_at, status, partner_params, request_hash)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                    (payment_id, idem_key, token, merchant_id, amount_paise, payment_kind.value,
                     f"INTENT:{payment_id}", _iso(now), "INTENT", params, fingerprint))
                self.conn.execute(
                    """INSERT INTO cases(id, payment_id, state, deadline_at, created_at, updated_at)
                       VALUES (?,?,?,?,?,?)""",
                    (case_id, payment_id, S.PENDING.value, _iso(deadline), _iso(now), _iso(now)))
                self._record_transition(case_id, None, S.PENDING, "payment created", now)
        # 2. Partner call, then 3. confirm. A failure here leaves the intent for recovery.
        confirmed = self._confirm_intent(payment_id)
        return {"duplicate": False, "payment_id": payment_id, "case_id": case_id,
                "status": "CONFIRMED" if confirmed else "INTENT"}

    def _confirm_intent(self, payment_id: str) -> bool:
        row = self._payment_row(payment_id)
        if row["status"] == "CONFIRMED":
            return True
        params = json.loads(row["partner_params"] or "{}")
        try:
            psp_ref = self.psp.create_payment(payment_id, outcome=params.get("outcome", "success"),
                                              reversal_mode=params.get("reversal_mode", "ok"))
        except PSPError as exc:
            log.warning("payment intent not yet confirmed by partner",
                        extra={"path": payment_id, "status": None})
            log.debug(str(exc))
            return False
        now = self.clock.now()
        with tx(self.conn):
            self.conn.execute("UPDATE payments SET psp_ref=?, status='CONFIRMED' "
                              "WHERE id=? AND status='INTENT'", (psp_ref, payment_id))
            audit.append(self.conn, "payment.confirmed", {"payment_id": payment_id}, _iso(now))
        return True

    def resolve_stale_intent(self, payment_id: str, *, principal_id: str, name: str, note: str) -> dict[str, Any]:
        """Ops closes an intent the partner never confirmed. Requires written evidence."""
        note = note.strip()
        if len(note) < 10:
            raise PivaanError("an evidence note of at least 10 characters is required")
        with self._lock:
            payment = self._payment_row(payment_id)
            if payment["status"] != "INTENT":
                raise Conflict("payment is not an unconfirmed intent")
            case_id = self._case_id_for_payment(payment_id)
            now = self.clock.now()
            with tx(self.conn):
                self.conn.execute("UPDATE payments SET status='VOIDED' WHERE id=? AND status='INTENT'",
                                  (payment_id,))
                self._move(case_id, S.CLOSED, f"ops resolved unconfirmed intent: {note}", now)
                audit.append(self.conn, "intent.voided", {
                    "payment_id": payment_id, "case_id": case_id, "by": name,
                    "principal": principal_id, "note": note}, _iso(now))
            return {"payment_id": payment_id, "case_id": case_id, "status": "VOIDED"}

    def mark_compensation_credited(self, entry_id: str, *, name: str, reference: str) -> dict[str, Any]:
        reference = reference.strip()
        if len(reference) < 4:
            raise PivaanError("a bank or transfer reference is required")
        with self._lock:
            row = self.conn.execute("SELECT * FROM compensation_entries WHERE id=?", (entry_id,)).fetchone()
            if row is None:
                raise NotFound(f"compensation entry {entry_id} not found")
            if row["status"] != "OWED":
                raise Conflict("compensation is not owed")
            now = self.clock.now()
            with tx(self.conn):
                self.conn.execute(
                    "UPDATE compensation_entries SET status='CREDITED', reference=?, updated_at=? "
                    "WHERE id=? AND status='OWED'", (reference, _iso(now), entry_id))
                audit.append(self.conn, "compensation.credited", {
                    "entry_id": entry_id, "by": name, "reference": reference}, _iso(now))
            return {"entry_id": entry_id, "status": "CREDITED"}

    def compensation_entries(self, status: str | None = None) -> list[dict[str, Any]]:
        if status:
            rows = self.conn.execute("SELECT * FROM compensation_entries WHERE status=? ORDER BY created_at",
                                     (status,)).fetchall()
        else:
            rows = self.conn.execute("SELECT * FROM compensation_entries ORDER BY created_at").fetchall()
        return [dict(r) for r in rows]

    def redact_old_payments(self, older_than_days: int) -> int:
        """Retention: replace payer tokens on closed cases older than the window. Returns rows changed."""
        cutoff = _iso(self.clock.now() - timedelta(days=older_than_days))
        with self._lock, tx(self.conn):
            cur = self.conn.execute(
                """UPDATE payments SET payer_token='redacted' WHERE created_at < ? AND payer_token != 'redacted'
                   AND id IN (SELECT payment_id FROM cases WHERE state='CLOSED')""", (cutoff,))
            audit.append(self.conn, "retention.redacted", {"rows": cur.rowcount,
                                                           "older_than_days": older_than_days},
                         _iso(self.clock.now()))
            return cur.rowcount

    def stale_intents(self, older_than_seconds: int = 900) -> list[dict[str, Any]]:
        """Payments the partner has never confirmed. Ops reviews these by hand."""
        cutoff = _iso(self.clock.now() - timedelta(seconds=older_than_seconds))
        rows = self.conn.execute(
            """SELECT p.id AS payment_id, p.merchant_id, p.amount_paise, p.created_at, c.id AS case_id
               FROM payments p JOIN cases c ON c.payment_id = p.id
               WHERE p.status = 'INTENT' AND p.created_at < ? ORDER BY p.created_at""",
            (cutoff,)).fetchall()
        return [dict(r) for r in rows]

    # ----------------------------------------------------------------- leases
    def _try_lease(self, case_id: str) -> bool:
        now = self.clock.now()
        until = now + timedelta(seconds=LEASE_SECONDS)
        cur = self.conn.execute(
            """UPDATE cases SET lease_owner=?, lease_until=?
               WHERE id=? AND (lease_until IS NULL OR lease_until < ?)""",
            (self._owner, _iso(until), case_id, _iso(now)))
        return cur.rowcount == 1

    def _release_lease(self, case_id: str) -> None:
        self.conn.execute("UPDATE cases SET lease_owner=NULL, lease_until=NULL "
                          "WHERE id=? AND lease_owner=?", (case_id, self._owner))

    def _claim_batch(self, limit: int) -> list[str]:
        """Lease up to `limit` open cases whose lease has expired or was never taken."""
        now = self.clock.now()
        until = now + timedelta(seconds=LEASE_SECONDS)
        lock_clause = " FOR UPDATE SKIP LOCKED" if self.conn.dialect == "postgres" else ""
        rows = self.conn.execute(
            f"""UPDATE cases SET lease_owner=?, lease_until=?
                WHERE id IN (
                    SELECT id FROM cases
                    WHERE state != ? AND (lease_until IS NULL OR lease_until < ?)
                    ORDER BY created_at LIMIT ?{lock_clause})
                RETURNING id""",
            (self._owner, _iso(until), S.CLOSED.value, _iso(now), limit)).fetchall()
        return [r["id"] for r in rows]

    # ------------------------------------------------------------ lifecycle tick
    def tick(self, case_id: str, actor: str = "system") -> dict[str, Any]:
        """Manual or API-triggered tick. Refuses if another worker holds the lease."""
        with self._lock:
            self._case_row(case_id)
            if not self._try_lease(case_id):
                raise Conflict(f"case {case_id} is being processed by another worker")
            try:
                self._tick_locked(case_id, actor)
            finally:
                self._release_lease(case_id)
            return self.case_view(case_id)

    def _tick_locked(self, case_id: str, actor: str) -> None:
        case = self._case_row(case_id)
        if S(case["state"]) == S.CLOSED:
            return
        payment = self._payment_row(case["payment_id"])
        if payment["status"] == "INTENT" and not self._confirm_intent(payment["id"]):
            return  # partner still cannot confirm the payment; try again later
        payment = self._payment_row(case["payment_id"])
        now = self.clock.now()

        known = payment["partner_status"]
        if known in ("SUCCESS", "FAILED", "REVERSED"):
            # A signed, terminal webhook is final. A late poll answering "pending" cannot undo it.
            status = known
        else:
            try:
                status = self.psp.get_status(payment["psp_ref"])
            except PSPError as exc:
                log.warning("partner status unavailable; case state left unchanged",
                            extra={"case_id": case_id, "status": None, "path": str(exc)})
                return
        with tx(self.conn):
            self._sync(case_id, status, now)

        case = self._case_row(case_id)
        state = S(case["state"])
        deadline = _parse(case["deadline_at"])
        past_deadline = now > deadline
        proposal = recommend(state, status, past_deadline, self._attempts(case_id))
        if proposal.action in ("REQUEST_REVERSAL", "ESCALATE") and self._reversal_in_flight(case_id):
            # A reversal is already with the partner. Asking again, or filing a complaint about a
            # payment being reversed, could move money twice. Hold until the partner confirms.
            proposal = Proposal("WAIT", 1.0, ("reversal already in flight; not re-requesting",))
        if proposal.action in ACTION_KEYS and self._action_done(case_id, proposal.action):
            proposal = recommend(S.CLOSED, status, past_deadline, 0)

        ctx = DecisionContext(
            actor=actor,
            paid_paise=payment["amount_paise"],
            psp_status=status,
            deadline_passed=past_deadline,
            approved=case["approved_at"] is not None,
            payer_recent_count=self._payer_recent(payment["payer_token"], now),
            automation_paused=safety.is_automation_paused(self.conn),
            merchant_recent_reversals=safety.merchant_reversals_since(
                self.conn, payment["merchant_id"], now),
            merchant_reversal_cap=self.merchant_reversal_cap,
        )
        verdict = evaluate(proposal, ctx)
        with tx(self.conn):
            self._record_decision(case_id, verdict, now)

        if verdict.verdict == "PROCEED":
            if proposal.action == "REQUEST_REVERSAL":
                self._do_reversal(case_id, payment, now)
            elif proposal.action == "ESCALATE":
                self._do_escalate(case_id, payment, now)

    def sweep(self) -> dict[str, Any]:
        """Claim due cases under leases and tick them. Safe to run on several replicas."""
        with self._lock:
            claimed = self._claim_batch(SWEEP_BATCH)
            try:
                for cid in claimed:
                    try:
                        self._tick_locked(cid, actor="system")
                    except Exception:
                        log.exception("tick failed", extra={"case_id": cid})
            finally:
                for cid in claimed:
                    self._release_lease(cid)
            violations = safety.report_invariants(self.conn, self.clock.now())
            return {"ticked": len(claimed), "case_ids": claimed,
                    "invariant_violations": len(violations)}

    def approve(self, case_id: str, approver: str) -> dict[str, Any]:
        with self._lock:
            now = self.clock.now()
            self._case_row(case_id)
            with tx(self.conn):
                self.conn.execute("UPDATE cases SET approved_at=?, updated_at=? WHERE id=?",
                                  (_iso(now), _iso(now), case_id))
                audit.append(self.conn, "case.approved",
                             {"case_id": case_id, "approver": approver}, _iso(now))
        return self.tick(case_id, actor=f"ops:{approver}")

    # ------------------------------------------------------------ state machine
    def _sync(self, case_id: str, status: str, now: datetime) -> None:
        """Apply partner facts and timers to the case. Caller holds a transaction."""
        case = self._case_row(case_id)
        state = S(case["state"])
        created = _parse(case["created_at"])
        deadline = _parse(case["deadline_at"])

        if state in (S.PENDING, S.STUCK):
            if status == "REVERSED":
                # A reversal can only follow a debit. If the partner's reversed event arrives before
                # any failed event (out-of-order delivery), infer the debit so the case can finish.
                self._move(case_id, S.DEBITED_NOT_CREDITED, "partner reports reversed; debit inferred", now)
                state = S.DEBITED_NOT_CREDITED
            elif status == "SUCCESS":
                self._move(case_id, S.SETTLED, "partner confirmed credit", now)
            elif status == "FAILED":
                self._move(case_id, S.DEBITED_NOT_CREDITED, "partner reports debited, not credited", now)
            elif state == S.PENDING and (now - created).total_seconds() >= self.stuck_after:
                self._move(case_id, S.STUCK, "pending beyond threshold", now)
        state = S(self._case_row(case_id)["state"])

        if state == S.DEBITED_NOT_CREDITED:
            self._move(case_id, S.AWAITING_REVERSAL, "reversal clock running", now)
            state = S.AWAITING_REVERSAL
        if state in (S.AWAITING_REVERSAL, S.OVERDUE, S.ESCALATED) and status == "REVERSED":
            self._finish_reversal(case_id, deadline, now)
            return
        if state == S.AWAITING_REVERSAL and now > deadline:
            self._move(case_id, S.OVERDUE, "reversal deadline passed", now)
        if S(self._case_row(case_id)["state"]) == S.SETTLED:
            self._move(case_id, S.CLOSED, "auto-close after settlement", now)

    def _finish_reversal(self, case_id: str, deadline: datetime, now: datetime) -> None:
        compensation = delay_compensation_paise(deadline, now)
        self.conn.execute("UPDATE cases SET compensation_paise=? WHERE id=?", (compensation, case_id))
        if compensation > 0:
            entry_id = "cmp_" + uuid.uuid4().hex[:12]
            self.conn.execute(
                """INSERT INTO compensation_entries(id, case_id, amount_paise, status, created_at, updated_at)
                   VALUES (?,?,?,?,?,?)""",
                (entry_id, case_id, compensation, "OWED", _iso(now), _iso(now)))
            audit.append(self.conn, "compensation.owed",
                         {"case_id": case_id, "amount_paise": compensation}, _iso(now))
        # A late reversal makes an earlier complaint moot. Withdraw it rather than leave it live.
        self.conn.execute(
            "UPDATE complaints SET withdrawn_at=? WHERE case_id=? AND withdrawn_at IS NULL",
            (_iso(now), case_id))
        self._move(case_id, S.REVERSED, "reversal confirmed by partner", now)
        self._move(case_id, S.CLOSED, "auto-close after reversal", now)

    def _move(self, case_id: str, to_state: S, reason: str, now: datetime) -> None:
        """Validate and apply a transition. Caller holds a transaction."""
        current = S(self._case_row(case_id)["state"])
        if to_state == current:
            return
        if to_state not in TRANSITIONS[current]:
            raise InvalidTransition(f"{current.value} -> {to_state.value} is not allowed")
        self.conn.execute("UPDATE cases SET state=?, updated_at=? WHERE id=?",
                          (to_state.value, _iso(now), case_id))
        self._record_transition(case_id, current, to_state, reason, now)

    def _record_transition(self, case_id: str, from_state: S | None, to_state: S,
                           reason: str, now: datetime) -> None:
        at = _iso(now)
        self.conn.execute(
            "INSERT INTO case_events(case_id, from_state, to_state, reason, at) VALUES (?,?,?,?,?)",
            (case_id, from_state.value if from_state else None, to_state.value, reason, at))
        data = {"case_id": case_id, "from": from_state.value if from_state else None,
                "to": to_state.value, "reason": reason}
        audit.append(self.conn, "case.transition", data, at)
        self.conn.execute("INSERT INTO outbox(topic, payload, created_at) VALUES (?,?,?)",
                          ("case.transition", json.dumps(data), at))

    # ------------------------------------------------------------------ actions
    def _do_reversal(self, case_id: str, payment: Any, now: datetime) -> None:
        key = ACTION_KEYS["REQUEST_REVERSAL"].format(case_id)
        try:
            result = self.psp.request_reversal(key, payment["psp_ref"])
        except PSPError as exc:
            with tx(self.conn):
                self._upsert_action(key, case_id, "REVERSAL", "FAILED", str(exc), now, bump=True)
                audit.append(self.conn, "action.failed",
                             {"case_id": case_id, "key": key, "error": str(exc)}, _iso(now))
            return
        with tx(self.conn):
            if result == "REVERSED":
                self._upsert_action(key, case_id, "REVERSAL", "DONE", None, now, bump=True)
                deadline = _parse(self._case_row(case_id)["deadline_at"])
                self._finish_reversal(case_id, deadline, now)
            else:
                self._upsert_action(key, case_id, "REVERSAL", "PENDING", None, now, bump=True)
                audit.append(self.conn, "action.pending", {"case_id": case_id, "key": key}, _iso(now))

    def _do_escalate(self, case_id: str, payment: Any, now: datetime) -> None:
        key = ACTION_KEYS["ESCALATE"].format(case_id)
        case = self._case_row(case_id)
        deadline = _parse(case["deadline_at"])
        body = render_complaint(
            case_id=case_id,
            psp_ref=payment["psp_ref"],
            amount_paise=payment["amount_paise"],
            kind=PaymentKind(payment["kind"]),
            merchant_id=payment["merchant_id"],
            paid_at=_parse(payment["created_at"]),
            deadline_at=deadline,
            now=now,
            compensation_paise=delay_compensation_paise(deadline, now),
        )
        with tx(self.conn):
            self.conn.execute("INSERT INTO complaints(case_id, body, created_at) VALUES (?,?,?)",
                              (case_id, body, _iso(now)))
            self._upsert_action(key, case_id, "ESCALATION", "DONE", None, now, bump=False)
            audit.append(self.conn, "action.escalated", {"case_id": case_id}, _iso(now))
            if S(case["state"]) == S.OVERDUE:
                self._move(case_id, S.ESCALATED, "complaint generated", now)

    def _upsert_action(self, key: str, case_id: str, kind: str, status: str,
                       error: str | None, now: datetime, bump: bool) -> None:
        prior = self.conn.execute("SELECT attempts FROM actions WHERE key=?", (key,)).fetchone()
        attempts = (prior["attempts"] if prior else 0) + (1 if bump else 0)
        self.conn.execute(
            """INSERT INTO actions(key, case_id, type, status, attempts, last_error, updated_at)
               VALUES (?,?,?,?,?,?,?)
               ON CONFLICT(key) DO UPDATE SET status=excluded.status, attempts=excluded.attempts,
               last_error=excluded.last_error, updated_at=excluded.updated_at""",
            (key, case_id, kind, status, attempts, error, _iso(now)))

    # --------------------------------------------------------------- decisions
    def _record_decision(self, case_id: str, verdict: Verdict, now: datetime) -> None:
        last = self.conn.execute(
            "SELECT verdict, action FROM decisions WHERE case_id=? ORDER BY id DESC LIMIT 1",
            (case_id,)).fetchone()
        if last and last["verdict"] == verdict.verdict and last["action"] == verdict.proposal.action:
            return  # log changes only, not repeated identical ticks
        record = verdict.to_record()
        self.conn.execute(
            """INSERT INTO decisions(case_id, action, confidence, verdict, gates_json,
               policy_version, at) VALUES (?,?,?,?,?,?,?)""",
            (case_id, verdict.proposal.action, verdict.proposal.confidence, verdict.verdict,
             json.dumps(record["gates"]), verdict.policy_version, _iso(now)))
        audit.append(self.conn, "decision", {"case_id": case_id, **record}, _iso(now))

    # ----------------------------------------------------------------- helpers
    def _case_row(self, case_id: str) -> Any:
        row = self.conn.execute("SELECT * FROM cases WHERE id=?", (case_id,)).fetchone()
        if row is None:
            raise NotFound(f"case {case_id} not found")
        return row

    def _payment_row(self, payment_id: str) -> Any:
        row = self.conn.execute("SELECT * FROM payments WHERE id=?", (payment_id,)).fetchone()
        if row is None:
            raise NotFound(f"payment {payment_id} not found")
        return row

    def _case_id_for_payment(self, payment_id: str) -> str | None:
        row = self.conn.execute("SELECT id FROM cases WHERE payment_id=?", (payment_id,)).fetchone()
        return row["id"] if row else None

    def _attempts(self, case_id: str) -> int:
        row = self.conn.execute("SELECT attempts FROM actions WHERE key=?",
                                (ACTION_KEYS["REQUEST_REVERSAL"].format(case_id),)).fetchone()
        return row["attempts"] if row else 0

    def _reversal_in_flight(self, case_id: str) -> bool:
        """True while the partner has accepted a reversal but not yet confirmed it (action row PENDING)."""
        row = self.conn.execute("SELECT status FROM actions WHERE key=?",
                                (ACTION_KEYS["REQUEST_REVERSAL"].format(case_id),)).fetchone()
        return bool(row and row["status"] == "PENDING")

    def _action_done(self, case_id: str, action: str) -> bool:
        row = self.conn.execute("SELECT status FROM actions WHERE key=?",
                                (ACTION_KEYS[action].format(case_id),)).fetchone()
        return bool(row and row["status"] == "DONE")

    def _payer_recent(self, token: str, now: datetime) -> int:
        since = _iso(now - timedelta(seconds=RISK_WINDOW_SECONDS))
        row = self.conn.execute(
            "SELECT COUNT(*) AS n FROM payments WHERE payer_token=? AND created_at>=?",
            (token, since)).fetchone()
        return int(row["n"])

    def case_merchant(self, case_id: str) -> str:
        row = self.conn.execute(
            "SELECT p.merchant_id FROM cases c JOIN payments p ON p.id = c.payment_id WHERE c.id=?",
            (case_id,)).fetchone()
        if row is None:
            raise NotFound(f"case {case_id} not found")
        return row["merchant_id"]

    # ------------------------------------------------------------------- reads
    def case_view(self, case_id: str) -> dict[str, Any]:
        case = self._case_row(case_id)
        payment = self._payment_row(case["payment_id"])
        now = self.clock.now()
        deadline = _parse(case["deadline_at"])
        events = [dict(r) for r in self.conn.execute(
            "SELECT from_state, to_state, reason, at FROM case_events WHERE case_id=? ORDER BY id",
            (case_id,)).fetchall()]
        decisions = [{**dict(r), "gates": json.loads(r["gates_json"])} for r in self.conn.execute(
            """SELECT action, confidence, verdict, gates_json, policy_version, at
               FROM decisions WHERE case_id=? ORDER BY id""", (case_id,)).fetchall()]
        for d in decisions:
            d.pop("gates_json", None)
        actions = [dict(r) for r in self.conn.execute(
            "SELECT key, type, status, attempts, last_error FROM actions WHERE case_id=?",
            (case_id,)).fetchall()]
        complaint_row = self.conn.execute(
            "SELECT body, created_at, withdrawn_at FROM complaints WHERE case_id=? ORDER BY id DESC LIMIT 1",
            (case_id,)).fetchone()
        return {
            "case_id": case_id,
            "state": case["state"],
            "payment_id": payment["id"],
            "psp_ref": payment["psp_ref"],
            "merchant_id": payment["merchant_id"],
            "kind": payment["kind"],
            "amount_paise": payment["amount_paise"],
            "paid_at": payment["created_at"],
            "deadline_at": case["deadline_at"],
            "seconds_to_deadline": int((deadline - now).total_seconds()),
            "compensation_paise": case["compensation_paise"],
            "approved": case["approved_at"] is not None,
            "automation_paused": safety.is_automation_paused(self.conn),
            "events": events,
            "decisions": decisions,
            "actions": actions,
            "complaint": dict(complaint_row) if complaint_row else None,
            "customer": customer_message(self._customer_facing_state(case_id, case["state"], events)),
        }

    @staticmethod
    def _customer_facing_state(case_id: str, state: str, events: list[dict[str, Any]]) -> str:
        """A closed case still has an outcome. Customers see how it ended, not just 'closed'."""
        if state != S.CLOSED.value:
            return state
        for event in reversed(events[:-1]):
            if event["to_state"] != S.CLOSED.value:
                return event["to_state"]
        return state

    def list_cases(self, limit: int = 50, merchant_id: str | None = None,
                   after: tuple[str, str] | None = None) -> dict[str, Any]:
        """Newest first. `after` is (created_at, case_id) from the previous page's next cursor."""
        now = self.clock.now()
        limit = max(1, min(limit, 200))
        clauses, args = [], []
        if merchant_id:
            clauses.append("p.merchant_id = ?")
            args.append(merchant_id)
        if after:
            clauses.append("(c.created_at, c.id) < (?, ?)")
            args.extend(after)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        rows = self.conn.execute(
            f"""SELECT c.id, c.state, c.deadline_at, c.compensation_paise, c.created_at, p.merchant_id,
                       p.amount_paise, p.kind, p.created_at AS paid_at
                FROM cases c JOIN payments p ON p.id = c.payment_id
                {where} ORDER BY c.created_at DESC, c.id DESC LIMIT ?""", (*args, limit + 1)).fetchall()
        page = rows[:limit]
        next_cursor = None
        if len(rows) > limit and page:
            last = page[-1]
            next_cursor = {"created_at": last["created_at"], "id": last["id"]}
        items = [{**{k: v for k, v in dict(r).items() if k != "created_at"},
                  "seconds_to_deadline": int((_parse(r["deadline_at"]) - now).total_seconds())}
                 for r in page]
        return {"cases": items, "next": next_cursor}

    def apply_partner_event(self, event_id: str, psp_ref: str, status: str) -> dict[str, Any]:
        """Apply an already-verified partner event. Duplicates are acknowledged and ignored."""
        with self._lock:
            now = self.clock.now()
            with tx(self.conn):
                cur = self.conn.execute(
                    """INSERT INTO webhook_events(event_id, received_at, psp_ref, status, result)
                       VALUES (?,?,?,?,?) ON CONFLICT(event_id) DO NOTHING""",
                    (event_id, _iso(now), psp_ref, status, "received"))
                if cur.rowcount == 0:
                    return {"duplicate": True}
                payment = self.conn.execute("SELECT id, partner_status FROM payments WHERE psp_ref=?",
                                            (psp_ref,)).fetchone()
                if payment is None:
                    self.conn.execute("UPDATE webhook_events SET result='unknown_reference' WHERE event_id=?",
                                      (event_id,))
                    audit.append(self.conn, "webhook.unknown_reference",
                                 {"event_id": event_id}, _iso(now))
                    return {"duplicate": False, "applied": False}
                verdict = webhooks.classify_transition(payment["partner_status"], status)
                if verdict != webhooks.APPLY:
                    # A stale or contradictory event must not overwrite what we already know.
                    self.conn.execute("UPDATE webhook_events SET result=? WHERE event_id=?",
                                      (verdict, event_id))
                    audit.append(self.conn, f"webhook.{verdict}",
                                 {"event_id": event_id, "held": payment["partner_status"],
                                  "received": status}, _iso(now))
                    log.warning("partner event set aside", extra={
                        "status": None, "path": f"{verdict} held={payment['partner_status']} got={status}"})
                    return {"duplicate": False, "applied": False, "reason": verdict}
                self.conn.execute(
                    "UPDATE payments SET partner_status=?, partner_status_at=? WHERE id=?",
                    (status, _iso(now), payment["id"]))
                self.conn.execute("UPDATE webhook_events SET result='applied' WHERE event_id=?",
                                  (event_id,))
                audit.append(self.conn, "webhook.applied",
                             {"event_id": event_id, "status": status}, _iso(now))
                case_id = self._case_id_for_payment(payment["id"])
            # Act on it now. If the case is busy, the next sweep picks it up.
            try:
                self.tick(case_id, actor="system")
            except Conflict:
                pass
            return {"duplicate": False, "applied": True, "case_id": case_id}

    def metrics(self) -> dict[str, Any]:
        states = {r["state"]: r["n"] for r in self.conn.execute(
            "SELECT state, COUNT(*) AS n FROM cases GROUP BY state").fetchall()}
        open_cases = sum(n for st, n in states.items() if st != "CLOSED")
        intents = self.conn.execute(
            "SELECT COUNT(*) AS n FROM payments WHERE status='INTENT'").fetchone()["n"]
        events = {r["result"]: r["n"] for r in self.conn.execute(
            "SELECT result, COUNT(*) AS n FROM webhook_events GROUP BY result").fetchall()}
        circuit = self.psp_breaker_snapshot()
        return {
            "cases_by_state": states,
            "cases_open": open_cases,
            "intents_unconfirmed": intents,
            "webhooks_by_result": events,
            "automation_paused": 1 if safety.is_automation_paused(self.conn) else 0,
            "invariant_violations": len(safety.check_invariants(self.conn)),
            "circuit_open": 1 if circuit and circuit.get("state") == "open" else 0,
            "compensation_owed_paise": self.conn.execute(
                "SELECT COALESCE(SUM(amount_paise),0) AS n FROM compensation_entries WHERE status='OWED'"
            ).fetchone()["n"],
            "reversals_in_flight": self.conn.execute(
                "SELECT COUNT(*) AS n FROM actions WHERE type='REVERSAL' AND status='PENDING'").fetchone()["n"],
            "findings_open": self.conn.execute(
                "SELECT COUNT(*) AS n FROM reconciliation_findings WHERE status='OPEN'").fetchone()["n"],
        }

    def psp_breaker_snapshot(self) -> dict[str, Any] | None:
        snapshot = getattr(self.psp.breaker, "snapshot", None)
        return snapshot() if callable(snapshot) else None

    def verify_audit(self) -> dict[str, Any]:
        return audit.verify(self.conn)

    def invariants(self) -> dict[str, Any]:
        return {"violations": safety.check_invariants(self.conn)}

    def case_view_flags(self) -> bool:
        return safety.is_automation_paused(self.conn)

    def pause_automation(self, by: str) -> dict[str, Any]:
        safety.set_automation_paused(self.conn, True, by=by, now=self.clock.now())
        return {"automation_paused": True}

    def request_resume(self, *, principal_id: str, name: str) -> dict[str, Any]:
        req = safety.request_resume(self.conn, principal_id=principal_id, name=name, now=self.clock.now())
        return {"resume_requested_by": req["name"], "expires_in_seconds": 3600}

    def confirm_resume(self, *, principal_id: str, name: str) -> dict[str, Any]:
        safety.confirm_resume(self.conn, principal_id=principal_id, name=name, now=self.clock.now())
        return {"automation_paused": False}

    def drain_outbox(self, publish) -> int:
        """Publish pending outbox rows with the given callable, then mark them published."""
        with self._lock:
            rows = self.conn.execute(
                "SELECT id, topic, payload FROM outbox WHERE published_at IS NULL ORDER BY id"
            ).fetchall()
            for row in rows:
                publish(row["topic"], json.loads(row["payload"]))
                with tx(self.conn):
                    self.conn.execute("UPDATE outbox SET published_at=? WHERE id=?",
                                      (_iso(self.clock.now()), row["id"]))
            return len(rows)

    # --------------------------------------------------------------- simulator
    def sim_resolve(self, payment_id: str, final: str) -> None:
        payment = self._payment_row(payment_id)
        if not hasattr(self.psp, "resolve"):
            raise PivaanError("simulator controls are not available on this partner adapter")
        self.psp.resolve(payment["psp_ref"], final)

    def sim_set_reversal_mode(self, payment_id: str, mode: str) -> None:
        payment = self._payment_row(payment_id)
        if not hasattr(self.psp, "set_reversal_mode"):
            raise PivaanError("simulator controls are not available on this partner adapter")
        self.psp.set_reversal_mode(payment["psp_ref"], mode)

    def advance_clock(self, seconds: float) -> str:
        if not isinstance(self.clock, ManualClock):
            raise PivaanError("clock can only be advanced in manual mode")
        return _iso(self.clock.advance(seconds))
