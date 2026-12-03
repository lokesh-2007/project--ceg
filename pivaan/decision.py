"""Recommender and deterministic decision gates.

The recommender proposes an action with a confidence and reasons. It has no
credentials and cannot call the partner. The gates are plain, versioned rules
that decide whether the proposal may be executed: PROCEED, NEEDS_APPROVAL,
WAIT, BLOCK, or NONE.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from .rules import (HARD_AMOUNT_CEILING_PAISE, MAX_REVERSAL_ATTEMPTS, MIN_CONFIDENCE,
                    RISK_MAX_PAYMENTS_IN_WINDOW, CaseState as S)

POLICY_VERSION = "2026-11.1"


@dataclass(frozen=True)
class Proposal:
    action: str                 # REQUEST_REVERSAL | ESCALATE | WAIT | NONE
    confidence: float
    reasons: tuple[str, ...]


@dataclass
class GateResult:
    name: str
    passed: bool
    detail: str
    needs_approval: bool = False


@dataclass
class DecisionContext:
    actor: str
    paid_paise: int
    psp_status: str
    deadline_passed: bool
    approved: bool
    payer_recent_count: int
    automation_paused: bool = False
    merchant_recent_reversals: int = 0
    merchant_reversal_cap: int = 50
    risk_max_payments: int = RISK_MAX_PAYMENTS_IN_WINDOW   # configurable; default is the policy value


@dataclass
class Verdict:
    verdict: str
    proposal: Proposal
    gates: list[GateResult] = field(default_factory=list)
    policy_version: str = POLICY_VERSION

    def to_record(self) -> dict[str, Any]:
        return {
            "verdict": self.verdict,
            "action": self.proposal.action,
            "confidence": self.proposal.confidence,
            "reasons": list(self.proposal.reasons),
            "gates": [asdict(g) for g in self.gates],
            "policy_version": self.policy_version,
        }


def recommend(state: S, psp_status: str, deadline_passed: bool, reversal_attempts: int) -> Proposal:
    if state in (S.CLOSED, S.SETTLED, S.REVERSED):
        return Proposal("NONE", 1.0, (f"case is {state.value}",))
    if psp_status == "SUCCESS":
        return Proposal("NONE", 1.0, ("PSP reports the payment succeeded",))
    retries_left = reversal_attempts < MAX_REVERSAL_ATTEMPTS

    if state == S.ESCALATED:
        if psp_status == "FAILED":
            return Proposal("REQUEST_REVERSAL", 0.8, ("complaint filed; retrying reversal",))
        return Proposal("WAIT", 0.7, ("complaint filed; awaiting partner",))
    if state == S.OVERDUE:
        if psp_status == "FAILED" and retries_left:
            return Proposal("REQUEST_REVERSAL", 0.9, ("deadline passed; retrying reversal",))
        return Proposal("ESCALATE", 0.9, ("deadline passed without reversal",))
    if state in (S.DEBITED_NOT_CREDITED, S.AWAITING_REVERSAL) and psp_status == "FAILED":
        if retries_left:
            return Proposal("REQUEST_REVERSAL", 0.95, ("PSP reports debited, not credited",))
        return Proposal("WAIT", 0.6, ("reversal attempts exhausted; waiting for deadline",))
    return Proposal("WAIT", 0.6, ("PSP status still pending",))


def evaluate(proposal: Proposal, ctx: DecisionContext) -> Verdict:
    if proposal.action == "NONE":
        return Verdict("NONE", proposal)
    if proposal.action == "WAIT":
        return Verdict("WAIT", proposal)

    gates: list[GateResult] = []
    gates.append(GateResult(
        "authority",
        passed=ctx.actor == "system" or ctx.approved,
        detail="system actor" if ctx.actor == "system"
        else ("human approval recorded" if ctx.approved else "actor not permitted"),
    ))
    gates.append(GateResult(
        "confidence",
        passed=proposal.confidence >= MIN_CONFIDENCE,
        detail=f"{proposal.confidence:.2f} vs floor {MIN_CONFIDENCE:.2f}",
    ))
    if proposal.action == "REQUEST_REVERSAL":
        gates.append(GateResult(
            "timing",
            passed=ctx.psp_status == "FAILED",
            detail=f"PSP status {ctx.psp_status}; reversal requires FAILED",
        ))
        gates.append(GateResult(
            "amount",
            passed=0 < ctx.paid_paise <= HARD_AMOUNT_CEILING_PAISE,
            detail=f"{ctx.paid_paise} paise against ceiling {HARD_AMOUNT_CEILING_PAISE}",
        ))
    elif proposal.action == "ESCALATE":
        gates.append(GateResult(
            "timing",
            passed=ctx.deadline_passed,
            detail="reversal deadline has passed" if ctx.deadline_passed
            else "reversal deadline has not passed",
        ))

    if proposal.action in ("REQUEST_REVERSAL", "ESCALATE"):
        gates.append(GateResult(
            "kill_switch",
            passed=not ctx.automation_paused,
            detail="automation paused by ops" if ctx.automation_paused else "automation active",
            needs_approval=ctx.automation_paused,
        ))
    if proposal.action == "REQUEST_REVERSAL":
        within_cap = ctx.merchant_recent_reversals < ctx.merchant_reversal_cap
        gates.append(GateResult(
            "merchant_daily_cap",
            passed=within_cap or ctx.approved,
            detail=f"{ctx.merchant_recent_reversals} reversals in 24h against cap {ctx.merchant_reversal_cap}",
            needs_approval=not within_cap,
        ))

    risk_ok = ctx.payer_recent_count <= ctx.risk_max_payments
    gates.append(GateResult(
        "risk",
        passed=risk_ok or ctx.approved,
        detail=f"{ctx.payer_recent_count} payments from this payer in the window",
        needs_approval=not risk_ok,
    ))

    hard_fail = any(not g.passed and not g.needs_approval for g in gates)
    needs_human = any(g.needs_approval and not g.passed for g in gates)
    if hard_fail:
        verdict = "BLOCK"
    elif needs_human and not ctx.approved:
        verdict = "NEEDS_APPROVAL"
    else:
        verdict = "PROCEED"
    return Verdict(verdict, proposal, gates)
