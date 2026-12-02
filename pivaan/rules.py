"""Domain rules: case states, legal transitions, reversal deadlines, and limits.

Reversal windows follow RBI circular RBI/2019-20/67 (20 Sep 2019), which sets
T+1 for P2P debits without credit and T+5 for merchant payments without
confirmation, with Rs 100 per day compensation for delay beyond the window.
T is the calendar date of the transaction. Verify against the current circular
text before quoting figures externally; this module is a model, not legal advice.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from enum import Enum

from .clock import IST

RBI_CIRCULAR = "RBI/2019-20/67 (DPSS.CO.PD No.629/02.01.014/2019-20), dated 20 September 2019"


class PaymentKind(str, Enum):
    P2P = "P2P"
    MERCHANT = "MERCHANT"


class CaseState(str, Enum):
    PENDING = "PENDING"                          # payment created, outcome not final
    STUCK = "STUCK"                              # pending beyond the threshold
    SETTLED = "SETTLED"                          # PSP confirmed the credit
    DEBITED_NOT_CREDITED = "DEBITED_NOT_CREDITED"  # PSP reports a final failure after debit
    AWAITING_REVERSAL = "AWAITING_REVERSAL"      # reversal requested or due, clock running
    OVERDUE = "OVERDUE"                          # reversal deadline passed, not reversed
    ESCALATED = "ESCALATED"                      # complaint generated
    REVERSED = "REVERSED"                        # PSP confirmed the reversal
    CLOSED = "CLOSED"                            # terminal


TRANSITIONS: dict[CaseState, set[CaseState]] = {
    CaseState.PENDING: {CaseState.STUCK, CaseState.SETTLED, CaseState.DEBITED_NOT_CREDITED,
                        CaseState.CLOSED},   # only via ops resolution of an unconfirmed intent
    CaseState.STUCK: {CaseState.SETTLED, CaseState.DEBITED_NOT_CREDITED},
    CaseState.DEBITED_NOT_CREDITED: {CaseState.AWAITING_REVERSAL, CaseState.REVERSED, CaseState.SETTLED},
    CaseState.AWAITING_REVERSAL: {CaseState.REVERSED, CaseState.OVERDUE, CaseState.SETTLED},
    CaseState.OVERDUE: {CaseState.ESCALATED, CaseState.REVERSED, CaseState.SETTLED},
    CaseState.ESCALATED: {CaseState.REVERSED, CaseState.SETTLED},
    CaseState.REVERSED: {CaseState.CLOSED},
    CaseState.SETTLED: {CaseState.CLOSED},
    CaseState.CLOSED: set(),
}

TERMINAL_STATES = {CaseState.CLOSED}

# Reversal window in calendar days after T (the transaction date).
REVERSAL_WINDOW_DAYS = {PaymentKind.P2P: 1, PaymentKind.MERCHANT: 5}

COMPENSATION_PER_DAY_PAISE = 10_000          # Rs 100 per day of delay beyond the window
STUCK_AFTER_SECONDS = 120                    # pending this long => case marked STUCK
RETAP_WINDOW_SECONDS = 120                   # same payer/merchant/amount inside this => blocked
RISK_WINDOW_SECONDS = 600                    # rolling window for payer velocity
RISK_MAX_PAYMENTS_IN_WINDOW = 5              # more than this => human approval needed
MAX_REVERSAL_ATTEMPTS = 3                    # tries before escalation
MIN_CONFIDENCE = 0.8                         # recommender confidence floor
HARD_AMOUNT_CEILING_PAISE = 2_000_000        # Rs 20,000 per transaction ceiling


def reversal_deadline(paid_at: datetime, kind: PaymentKind) -> datetime:
    """End of the day T+N in IST, where T is the transaction's calendar date."""
    local_day = paid_at.astimezone(IST).date()
    due = local_day + timedelta(days=REVERSAL_WINDOW_DAYS[kind])
    return datetime(due.year, due.month, due.day, 23, 59, 59, tzinfo=IST)


def delay_compensation_paise(deadline: datetime, now: datetime) -> int:
    """Rs 100 for each full calendar day the reversal was late beyond the deadline."""
    late_days = (now.astimezone(IST).date() - deadline.astimezone(IST).date()).days
    return max(0, late_days) * COMPENSATION_PER_DAY_PAISE


def paise_to_rupees(paise: int) -> str:
    return f"Rs {paise / 100:,.2f}"
