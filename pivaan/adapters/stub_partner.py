"""A stand-in partner that behaves the way a real partner might: slow or lost replies,
duplicate deliveries, and reversals that complete late. It implements the same PSPAdapter contract
as SimulatedPSP, so the same contract tests run against both.

Faults are scripted per operation, so tests are deterministic:
    StubPartnerAdapter(faults={"create": ["timeout_after_create"], "status": ["timeout"]})
Each list is consumed one entry per call. Unlisted calls succeed normally.
"""
from __future__ import annotations

from typing import Any

from ..psp import (FAILED, PENDING, REVERSED, SUCCESS, OUTCOMES, REVERSAL_MODES,
                   PermanentPSPError, SimulatedPSP, TransientPSPError)


class StubPartnerAdapter(SimulatedPSP):
    def __init__(self, faults: dict[str, list[str]] | None = None) -> None:
        super().__init__()
        self._faults: dict[str, list[str]] = {k: list(v) for k, v in (faults or {}).items()}
        self.calls: dict[str, int] = {}

    def _next_fault(self, op: str) -> str | None:
        self.calls[op] = self.calls.get(op, 0) + 1
        queue = self._faults.get(op)
        return queue.pop(0) if queue else None

    def create_payment(self, local_id: str, *, outcome: str = "success",
                       reversal_mode: str = "ok") -> str:
        fault = self._next_fault("create")
        if fault == "timeout":                       # request never arrived
            raise TransientPSPError("partner timed out before receiving the request")
        ref = super().create_payment(local_id, outcome=outcome, reversal_mode=reversal_mode)
        if fault == "timeout_after_create":          # request arrived and was processed; reply lost
            raise TransientPSPError("partner timed out after creating the payment")
        return ref

    def get_status(self, psp_ref: str) -> str:
        fault = self._next_fault("status")
        if fault == "timeout":
            raise TransientPSPError("status request timed out")
        if fault == "stale_pending":                 # answers from a cache that predates the final state
            self._get(psp_ref)
            return PENDING
        return super().get_status(psp_ref)

    def request_reversal(self, idempotency_key: str, psp_ref: str) -> str:
        fault = self._next_fault("reversal")
        if fault == "timeout":
            raise TransientPSPError("reversal request timed out")
        if fault == "pending_then_ok":               # accepted, completes on a later call
            if idempotency_key not in self._reversal_results:
                self._get(psp_ref)
                self._reversal_results.setdefault("__pending__:" + idempotency_key, PENDING)
                return PENDING
        return super().request_reversal(idempotency_key, psp_ref)
