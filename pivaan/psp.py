"""Payment-partner adapter boundary.

Pi Vaani only talks to a PSP through this interface. Production adapters
implement the same three calls against a real partner's sandbox or API.
SimulatedPSP is for the demo and tests; it can be told to misbehave.
"""
from __future__ import annotations

import uuid
from typing import Protocol

PENDING = "PENDING"
SUCCESS = "SUCCESS"
FAILED = "FAILED"        # debited, not credited
REVERSED = "REVERSED"

OUTCOMES = {"success": SUCCESS, "debited_not_credited": FAILED, "pending": PENDING}
REVERSAL_MODES = {"ok", "fail", "never"}


class PSPError(Exception):
    """Base class for partner-call failures."""


class TransientPSPError(PSPError):
    """Timeout or temporary outage. Safe to retry with the same idempotency key."""


class PermanentPSPError(PSPError):
    """The partner rejected the request. Retrying will not help."""


class PSPAdapter(Protocol):
    def create_payment(self, local_id: str, *, outcome: str, reversal_mode: str) -> str: ...
    def get_status(self, psp_ref: str) -> str: ...
    def request_reversal(self, idempotency_key: str, psp_ref: str) -> str: ...


class SimulatedPSP:
    """In-memory partner. Reversal modes: ok (succeeds), fail (raises), never (stays pending).

    Contract: create_payment is idempotent on local_id, so retrying after a timeout
    returns the original reference instead of creating a second payment.
    """

    def __init__(self) -> None:
        self._payments: dict[str, dict[str, str]] = {}
        self._by_local: dict[str, str] = {}
        self._reversal_results: dict[str, str] = {}   # idempotency key -> terminal result

    def create_payment(self, local_id: str, *, outcome: str = "success",
                       reversal_mode: str = "ok") -> str:
        if outcome not in OUTCOMES:
            raise ValueError(f"unknown outcome {outcome!r}")
        if reversal_mode not in REVERSAL_MODES:
            raise ValueError(f"unknown reversal mode {reversal_mode!r}")
        if local_id in self._by_local:
            return self._by_local[local_id]
        ref = "SIM" + uuid.uuid4().hex[:12].upper()
        self._by_local[local_id] = ref
        self._payments[ref] = {"local_id": local_id, "status": OUTCOMES[outcome],
                               "reversal_mode": reversal_mode}
        return ref

    def get_status(self, psp_ref: str) -> str:
        return self._get(psp_ref)["status"]

    def request_reversal(self, idempotency_key: str, psp_ref: str) -> str:
        if idempotency_key in self._reversal_results:
            return self._reversal_results[idempotency_key]
        payment = self._get(psp_ref)
        if payment["status"] == REVERSED:
            self._reversal_results[idempotency_key] = REVERSED
            return REVERSED
        if payment["status"] != FAILED:
            raise PermanentPSPError(f"payment is {payment['status']}; only debited-not-credited can be reversed")
        mode = payment["reversal_mode"]
        if mode == "fail":
            raise TransientPSPError("partner timeout during reversal")
        if mode == "never":
            return PENDING          # accepted but not completed; not cached, so it can complete later
        payment["status"] = REVERSED
        self._reversal_results[idempotency_key] = REVERSED
        return REVERSED

    # Simulator controls (not part of the production adapter contract)
    def resolve(self, psp_ref: str, final: str) -> None:
        if final not in (SUCCESS, FAILED):
            raise ValueError("final must be SUCCESS or FAILED")
        self._get(psp_ref)["status"] = final

    def set_reversal_mode(self, psp_ref: str, mode: str) -> None:
        if mode not in REVERSAL_MODES:
            raise ValueError(f"unknown reversal mode {mode!r}")
        self._get(psp_ref)["reversal_mode"] = mode

    def _get(self, psp_ref: str) -> dict[str, str]:
        if psp_ref not in self._payments:
            raise PermanentPSPError(f"unknown psp reference {psp_ref}")
        return self._payments[psp_ref]
