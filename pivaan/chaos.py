"""Failure scenarios run against the real service. Each one checks behaviour and invariants.

Run:  python scripts/chaos.py        (exit status 1 if any scenario fails)

These are repeatable tests of failure behaviour. They use a simulated partner and a
controllable clock, so they run in seconds and make no network calls.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Callable

from . import webhooks
from .clock import ManualClock
from .db import connect
from .errors import Conflict
from .psp import SimulatedPSP, TransientPSPError
from .resilience import DBCircuitBreaker
from .service import PivaanService

SECRET = "chaos-webhook-secret-0123456789abcdef"


@dataclass
class Result:
    name: str
    passed: bool
    detail: str


class FlappingPSP(SimulatedPSP):
    """Fails two calls in every three with a transient error."""

    def __init__(self) -> None:
        super().__init__()
        self._n = 0

    def _maybe_fail(self) -> None:
        self._n += 1
        if self._n % 3 != 0:
            raise TransientPSPError("flap")

    def get_status(self, psp_ref):
        self._maybe_fail()
        return super().get_status(psp_ref)

    def request_reversal(self, key, psp_ref):
        self._maybe_fail()
        return super().request_reversal(key, psp_ref)


class DownPSP(SimulatedPSP):
    """Partner outage: every call fails until `up` is set."""

    def __init__(self) -> None:
        super().__init__()
        self.up = False

    def _check(self) -> None:
        if not self.up:
            raise TransientPSPError("partner unreachable")

    def get_status(self, psp_ref):
        self._check()
        return super().get_status(psp_ref)

    def request_reversal(self, key, psp_ref):
        self._check()
        return super().request_reversal(key, psp_ref)


def _service(psp=None):
    clock = ManualClock()
    conn = connect(":memory:")
    psp = psp or SimulatedPSP()
    breaker = DBCircuitBreaker(conn, "partner", failure_threshold=3, reset_timeout=60, clock=clock)
    svc = PivaanService(conn, psp, clock, breaker=breaker, gateway_sleep=lambda _s: None)
    return svc, clock, psp


def _pay(svc, n, *, merchant=None, **kw):
    params = dict(payer_vpa=f"user{n}@upi", merchant_id=merchant or f"m{n % 5}",
                  amount_paise=1000 + n, kind="MERCHANT")
    params.update(kw)
    return svc.create_payment(idem_key=f"chaos-{n:06d}", **params)


def _clean(svc) -> bool:
    return svc.invariants()["violations"] == []


def flaky_partner_still_settles():
    svc, clock, _ = _service(FlappingPSP())
    cases = [_pay(svc, n, sim_outcome="debited_not_credited") for n in range(10)]
    for _ in range(6):
        svc.sweep()
        clock.advance(60)
    states = [svc.case_view(c["case_id"])["state"] for c in cases]
    ok = all(s == "CLOSED" for s in states) and _clean(svc)
    return Result("flaky partner (2 of 3 calls fail)", ok, f"states={sorted(set(states))}")


def duplicate_webhooks_apply_once():
    svc, clock, _ = _service()
    p = _pay(svc, 200, sim_outcome="pending")
    psp_ref = svc._payment_row(p["payment_id"])["psp_ref"]
    outcomes = [svc.apply_partner_event("evt-dup-1", psp_ref, "SUCCESS") for _ in range(5)]
    applied = sum(1 for o in outcomes if o.get("applied"))
    dup = sum(1 for o in outcomes if o.get("duplicate"))
    ok = applied == 1 and dup == 4 and svc.case_view(p["case_id"])["state"] == "CLOSED"
    return Result("duplicate webhook delivered 5 times", ok, f"applied={applied} duplicates={dup}")


def late_pending_cannot_undo_success():
    svc, clock, psp = _service()
    p = _pay(svc, 210, sim_outcome="pending")
    psp_ref = svc._payment_row(p["payment_id"])["psp_ref"]
    svc.apply_partner_event("evt-final-1", psp_ref, "SUCCESS")
    psp._payments[psp_ref]["status"] = "PENDING"          # stale poll answers pending
    svc.tick(p["case_id"])
    state = svc.case_view(p["case_id"])["state"]
    return Result("stale 'pending' poll after signed success", state == "CLOSED", f"state={state}")


def webhook_forgery_and_replay_rejected():
    body = json.dumps({"event_id": "evt-forge", "type": "payment.status",
                       "data": {"psp_ref": "X", "status": "SUCCESS"}}).encode()
    now = 1_800_000_000
    ts = str(now)
    good = webhooks.sign(SECRET, now, body)
    checks = []
    try:
        webhooks.verify_and_parse(SECRET, timestamp_header=ts, signature_header=good,
                                  body=body.replace(b"SUCCESS", b"FAILED"), now_epoch=now)
        checks.append(False)
    except webhooks.BadSignature:
        checks.append(True)                                   # tampered body
    try:
        webhooks.verify_and_parse(SECRET, timestamp_header=str(now - 3600), signature_header=webhooks.sign(SECRET, now - 3600, body),
                                  body=body, now_epoch=now)
        checks.append(False)
    except webhooks.StaleTimestamp:
        checks.append(True)                                   # replay of an old event
    try:
        webhooks.verify_and_parse("wrong-secret-0123456789abcdefghij", timestamp_header=ts,
                                  signature_header=good, body=body, now_epoch=now)
        checks.append(False)
    except webhooks.BadSignature:
        checks.append(True)                                   # signed with the wrong key
    return Result("forged, tampered and replayed webhooks", all(checks), f"rejected={sum(checks)}/3")


def partner_outage_then_recovery():
    psp = DownPSP()
    svc, clock, _ = _service(psp)
    cases = [_pay(svc, n, sim_outcome="debited_not_credited", merchant=f"o{n}") for n in range(4)]
    for _ in range(4):
        svc.sweep()
        clock.advance(30)
    # While the partner is unreachable we have no evidence of failure, so no case may claim
    # one. Only timers (STUCK) may move a case; it must never reach DEBITED_NOT_CREDITED or beyond.
    untouched = all(svc.case_view(c["case_id"])["state"] in ("PENDING", "STUCK") for c in cases)
    circuit_open = svc.psp.breaker.snapshot()["state"] == "open"
    no_false_actions = all(not svc.case_view(c["case_id"])["actions"] or
                           all(a["status"] != "DONE" for a in svc.case_view(c["case_id"])["actions"])
                           for c in cases)
    psp.up = True
    clock.advance(120)
    svc.sweep()
    closed = all(svc.case_view(c["case_id"])["state"] == "CLOSED" for c in cases)
    ok = untouched and circuit_open and no_false_actions and closed and _clean(svc)
    return Result("partner outage, then recovery", ok,
                  f"unchanged_during_outage={untouched} circuit_opened={circuit_open} recovered={closed}")


def retap_storm_creates_one_case():
    svc, clock, _ = _service()
    created, blocked = 0, 0
    for n in range(30):
        try:
            svc.create_payment(idem_key=f"storm-{n:04d}", payer_vpa="storm@upi", merchant_id="shop",
                               amount_paise=5000, kind="MERCHANT", sim_outcome="pending")
            created += 1
        except Conflict:
            blocked += 1
    return Result("retap storm (30 taps in one second)", created == 1 and blocked == 29,
                  f"created={created} blocked={blocked}")


def kill_switch_during_incident():
    svc, clock, _ = _service()
    svc.pause_automation(by="ops-a")
    cases = [_pay(svc, n, sim_outcome="debited_not_credited", merchant=f"k{n}") for n in range(3)]
    svc.sweep()
    held = all(svc.case_view(c["case_id"])["state"] == "AWAITING_REVERSAL" for c in cases)
    svc.request_resume(principal_id="id-a", name="ops-a")
    svc.confirm_resume(principal_id="id-b", name="ops-b")
    svc.sweep()
    released = all(svc.case_view(c["case_id"])["state"] == "CLOSED" for c in cases)
    return Result("kill switch during an incident", held and released and _clean(svc),
                  f"held_while_paused={held} released_after_resume={released}")


def crash_after_intent_recovers_once():
    class CreateTimesOutAfterCreating(SimulatedPSP):
        def __init__(self):
            super().__init__()
            self.fail = 3

        def create_payment(self, local_id, **kw):
            if self.fail:
                self.fail -= 1
                super().create_payment(local_id, **kw)        # created, reply lost
                raise TransientPSPError("reply lost")
            return super().create_payment(local_id, **kw)

    psp = CreateTimesOutAfterCreating()
    svc, clock, _ = _service(psp)
    p = _pay(svc, 300, sim_outcome="success")
    clock.advance(61)          # the breaker opened on the failed create; wait out its cooldown
    svc.sweep()
    row = svc._payment_row(p["payment_id"])
    ok = row["status"] == "CONFIRMED" and len(psp._payments) == 1 and _clean(svc)
    return Result("crash between partner call and database write", ok,
                  f"status={row['status']} partner_payments={len(psp._payments)}")


def http_partner_timeouts_and_lost_replies():
    """Real transport behaviour: a create whose reply is lost, then a create that times out.
    Neither may create a second partner payment, and both must settle after recovery."""
    from .adapters.http_partner import HttpPSPAdapter
    from .adapters.stub_partner import StubPartner
    stub = StubPartner(lose_next_creates=1)
    url = stub.start()
    try:
        adapter = HttpPSPAdapter(url, timeout=1.0)
        svc, clock, _ = _service(adapter)
        first = [_pay(svc, 500 + n, sim_outcome="success", merchant=f"h{n}") for n in range(3)]
        clock.advance(61)                        # the breaker opened on the lost reply; wait it out
        svc.sweep()
        confirmed_first = all(svc._payment_row(p["payment_id"])["status"] == "CONFIRMED" for p in first)
        # Now the partner is slow: the client gives up before the reply arrives.
        stub.delay_seconds = 0.5
        adapter.timeout = 0.05
        slow = _pay(svc, 510, sim_outcome="success", merchant="slow")
        slow_status = svc._payment_row(slow["payment_id"])["status"]
        stub.delay_seconds = 0.0
        adapter.timeout = 1.0
        clock.advance(61)
        svc.sweep()
        import time as _t
        _t.sleep(0.6)                            # let the slow server thread finish its create
        slow_done = svc._payment_row(slow["payment_id"])["status"] == "CONFIRMED"
        partner_payments = len(stub.psp._payments)
        ok = (confirmed_first and slow_status == "INTENT" and slow_done
              and partner_payments == 4 and _clean(svc))
        return Result("partner timeouts and lost replies over HTTP", ok,
                      f"confirmed_first={confirmed_first} slow_intent={slow_status == 'INTENT'} "
                      f"slow_settled={slow_done} partner_payments={partner_payments}")
    finally:
        stub.stop()


def out_of_order_callbacks_do_not_change_the_outcome():
    """Partner sends FAILED then SUCCESS, but our system receives them reversed, so the stale
    FAILED is applied last. The partner's current status is authoritative, so the case must
    settle as success and no reversal may be requested."""
    from .adapters.http_partner import HttpPSPAdapter
    from .adapters.stub_partner import StubPartner
    stub = StubPartner()
    url = stub.start()
    try:
        svc, clock, _ = _service(HttpPSPAdapter(url, timeout=1.0))
        p = _pay(svc, 600, sim_outcome="pending")
        ref = svc._payment_row(p["payment_id"])["psp_ref"]
        stub.psp.resolve(ref, "SUCCESS")                 # the partner's truth
        stub.emit("cb-1", ref, "FAILED")                 # produced first
        stub.emit("cb-2", ref, "SUCCESS")                # produced second
        for cb in reversed(stub.callbacks):              # delivered out of order
            svc.apply_partner_event(cb.event_id, cb.psp_ref, cb.status)
        svc.tick(p["case_id"])
        state = svc.case_view(p["case_id"])["state"]
        reversals = len(stub.psp._reversal_results)
        ok = state == "CLOSED" and reversals == 0 and _clean(svc)
        return Result("out-of-order partner callbacks", ok, f"state={state} reversals={reversals}")
    finally:
        stub.stop()


SCENARIOS: list[Callable[[], Result]] = [
    flaky_partner_still_settles,
    duplicate_webhooks_apply_once,
    late_pending_cannot_undo_success,
    webhook_forgery_and_replay_rejected,
    partner_outage_then_recovery,
    retap_storm_creates_one_case,
    kill_switch_during_incident,
    crash_after_intent_recovers_once,
    http_partner_timeouts_and_lost_replies,
    out_of_order_callbacks_do_not_change_the_outcome,
]


def run_all() -> list[Result]:
    results = []
    for scenario in SCENARIOS:
        try:
            results.append(scenario())
        except Exception as exc:  # a crashing scenario is a failure, reported as such
            results.append(Result(scenario.__name__, False, f"raised {type(exc).__name__}: {exc}"))
    return results
