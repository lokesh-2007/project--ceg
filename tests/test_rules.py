from datetime import datetime

from pivaan.clock import IST
from pivaan.rules import (COMPENSATION_PER_DAY_PAISE, PaymentKind, delay_compensation_paise,
                          reversal_deadline)


def test_p2p_deadline_is_end_of_next_calendar_day():
    paid = datetime(2026, 11, 30, 10, 0, tzinfo=IST)
    due = reversal_deadline(paid, PaymentKind.P2P)
    assert due == datetime(2026, 12, 1, 23, 59, 59, tzinfo=IST)


def test_merchant_deadline_is_t_plus_five():
    paid = datetime(2026, 11, 30, 23, 30, tzinfo=IST)
    due = reversal_deadline(paid, PaymentKind.MERCHANT)
    assert due.date().isoformat() == "2026-12-05"


def test_compensation_is_zero_on_deadline_day_and_counts_full_days_after():
    due = datetime(2026, 12, 1, 23, 59, 59, tzinfo=IST)
    assert delay_compensation_paise(due, datetime(2026, 12, 1, 18, 0, tzinfo=IST)) == 0
    assert delay_compensation_paise(due, datetime(2026, 12, 2, 9, 0, tzinfo=IST)) == COMPENSATION_PER_DAY_PAISE
    assert delay_compensation_paise(due, datetime(2026, 12, 4, 9, 0, tzinfo=IST)) == 3 * COMPENSATION_PER_DAY_PAISE
