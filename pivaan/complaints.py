"""Complaint drafts for the customer to send to the bank or the RBI ombudsman."""
from __future__ import annotations

from datetime import datetime

from .clock import IST
from .rules import (COMPENSATION_PER_DAY_PAISE, RBI_CIRCULAR, REVERSAL_WINDOW_DAYS,
                    PaymentKind, paise_to_rupees)


def render_complaint(*, case_id: str, psp_ref: str, amount_paise: int, kind: PaymentKind,
                     merchant_id: str, paid_at: datetime, deadline_at: datetime,
                     now: datetime, compensation_paise: int) -> str:
    days = REVERSAL_WINDOW_DAYS[kind]
    payee = ("person-to-person transfer" if kind == PaymentKind.P2P
             else f"payment to merchant {merchant_id}")
    lines = [
        f"Subject: Failed UPI payment not reversed within the RBI timeline (ref {psp_ref})",
        "",
        "To: Nodal Officer / Grievance Redressal Officer, [bank name]",
        "",
        "I am writing to report a payment that was debited from my account but was not completed.",
        "",
        f"Transaction reference: {psp_ref}",
        f"Internal case reference: {case_id}",
        f"Amount: {paise_to_rupees(amount_paise)}",
        f"Type: {payee}",
        f"Transaction date: {paid_at.astimezone(IST):%d %b %Y, %H:%M} IST",
        f"Reversal due by: {deadline_at.astimezone(IST):%d %b %Y} (T+{days})",
        f"Reversal not received as of: {now.astimezone(IST):%d %b %Y, %H:%M} IST",
        "",
        f"Under RBI circular {RBI_CIRCULAR}, the reversal must be completed within the "
        f"stated timeline and compensation of {paise_to_rupees(COMPENSATION_PER_DAY_PAISE)} "
        "per day of delay beyond it is payable to me without a claim.",
        f"Compensation accrued to date: {paise_to_rupees(compensation_paise)}.",
        "",
        "Please (1) reverse the amount, (2) credit the delay compensation, and "
        "(3) confirm the reversal reference in writing.",
        "If this is not resolved, I will escalate to the RBI Integrated Ombudsman Scheme, 2021.",
        "",
        "Regards,",
        "[customer name]",
    ]
    return "\n".join(lines)
