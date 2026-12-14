"""Plain-language status for customers and merchants. Internal state names never reach them.

Wording is English only. Hindi and Tamil versions need review by native speakers before use.
"""
from __future__ import annotations

MESSAGES = {
    "PENDING": ("We are checking your payment. Please do not pay again for this order.", "checking"),
    "STUCK": ("Your payment is taking longer than usual. We are still checking it. Please do not pay again.", "checking"),
    "SETTLED": ("Your payment went through.", "completed"),
    "DEBITED_NOT_CREDITED": ("Your payment failed after the amount was debited. Your money is being returned.", "refund_in_progress"),
    "AWAITING_REVERSAL": ("Your money is being returned. This normally takes up to the timeline shown on your bank statement.", "refund_in_progress"),
    "OVERDUE": ("The return of your money is later than expected. We have escalated this for you.", "escalated"),
    "ESCALATED": ("Your complaint has been filed. We are following it up with your bank.", "escalated"),
    "REVERSED": ("Your money has been returned.", "refunded"),
    "CLOSED": ("This case is closed.", "closed"),
}


LABELS = {
    "checking": "Checking",
    "completed": "Completed",
    "refund_in_progress": "Refund in progress",
    "escalated": "Escalated to bank",
    "refunded": "Refunded",
    "closed": "Closed",
}


def customer_message(state: str) -> dict[str, str]:
    text, category = MESSAGES.get(state, ("We are looking into this payment.", "checking"))
    return {"message": text, "category": category, "label": LABELS[category]}
