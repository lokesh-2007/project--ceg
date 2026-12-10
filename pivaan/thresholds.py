"""Single source of truth for tunable thresholds: value, unit, and why it is set where it is.

docs/THRESHOLDS.md is generated from this module by scripts/gen_thresholds.py. Do not edit the doc by hand.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Threshold:
    name: str
    env: str
    default: str
    unit: str
    owner: str
    rationale: str


THRESHOLDS = [
    Threshold("Stuck after", "PIVAAN_STUCK_AFTER_SECONDS", "120", "seconds", "Engineering",
              "Long enough that normal partner latency does not mark a healthy payment stuck; short enough that a customer sees a status within two minutes."),
    Threshold("Retap window", "(fixed in code)", "120", "seconds", "Engineering",
              "Matches stuck-after so a retap during the check is blocked, not double-charged."),
    Threshold("Merchant daily reversal cap", "PIVAAN_MERCHANT_DAILY_REVERSAL_CAP", "50", "reversals per 24 h", "Business",
              "Caps the damage a bad merchant dataset can do in one day; above it, a human decides."),
    Threshold("Payer velocity limit", "(fixed in code)", "5 in 600 s", "payments", "Risk",
              "Five payments in ten minutes from one payer is unusual for a consumer; above it needs approval."),
    Threshold("Breaker failures", "PIVAAN_BREAKER_FAILURES", "3", "consecutive failures", "Engineering",
              "Three in a row is a partner problem, not noise; fewer would trip on single timeouts."),
    Threshold("Breaker reset", "PIVAAN_BREAKER_RESET_SECONDS", "30", "seconds", "Engineering",
              "Gives a struggling partner room to recover before one probe tests it."),
    Threshold("Reversal attempts", "(fixed in code)", "3", "attempts", "Engineering",
              "After three failed reversals the case moves to overdue and is escalated; retrying longer hides the problem."),
    Threshold("Intent stale", "(fixed in code)", "900", "seconds", "Operations",
              "Unconfirmed for fifteen minutes is unusual enough to list for a human."),
    Threshold("Lease", "(fixed in code)", "60", "seconds", "Engineering",
              "Long enough for one tick; short enough that a crashed worker's cases are picked up within a minute."),
    Threshold("Resume request expiry", "(fixed in code)", "3600", "seconds", "Operations",
              "A resume request older than an hour is stale; the second operator must ask again."),
    Threshold("Rate limit", "PIVAAN_RATE_LIMIT_PER_MINUTE", "120", "requests per minute per key", "Engineering",
              "Enough for a dashboard and a script; low enough to stop a runaway client."),
    Threshold("Retention", "PIVAAN_RETENTION_DAYS", "365", "days", "Compliance",
              "PLACEHOLDER. Legal decides. Do not treat 365 as a considered value."),
    Threshold("Compensation per day", "(fixed in code)", "Rs 100", "per day late", "Compliance",
              "Taken from RBI/2019-20/67. Verify against the current circular text before any change."),
    Threshold("Maximum transaction", "(fixed in code)", "Rs 20,000", "per transaction", "Risk",
              "Ceiling on automatic reversals. Larger amounts always need a human."),
]
