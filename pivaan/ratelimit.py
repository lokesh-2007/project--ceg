"""Sliding-window rate limiting with counters in the database, so every replica shares the count.

The estimate blends two adjacent fixed windows (the "sliding window counter" technique):

    estimated = previous_window_count * (1 - elapsed_fraction) + current_window_count

A client that spends its whole allowance at the end of one window gets almost nothing at the start of
the next, so the edge burst of a plain fixed window (up to twice the limit within a few seconds) is gone.
The estimate assumes the previous window's requests were spread evenly, so it can be off by a small
amount in either direction. That is the price of using two counters instead of storing every request.

Rejected requests are not counted, so a client that keeps retrying while blocked does not extend its
own block. Storage is the same table as the old fixed-window limiter, so no migration is needed.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

WINDOW_SECONDS = 60
KEEP_WINDOWS = 5


def estimate(previous: int, current: int, elapsed_fraction: float) -> float:
    """Requests counted in the sliding window that ends now."""
    return previous * (1.0 - elapsed_fraction) + current


def hit(conn: Any, bucket: str, now: datetime, limit_per_window: int) -> bool:
    """Count one request. Returns False if it would put the bucket over its limit."""
    ts = now.timestamp()
    win = int(ts) // WINDOW_SECONDS
    elapsed_fraction = (ts - win * WINDOW_SECONDS) / WINDOW_SECONDS
    row = conn.execute(
        """INSERT INTO rate_limits(bucket, win, count) VALUES (?,?,1)
           ON CONFLICT(bucket, win) DO UPDATE SET count = rate_limits.count + 1
           RETURNING count""",
        (bucket, win)).fetchone()
    current = int(row["count"])
    prev_row = conn.execute("SELECT count FROM rate_limits WHERE bucket = ? AND win = ?",
                            (bucket, win - 1)).fetchone()
    previous = int(prev_row["count"]) if prev_row else 0
    allowed = estimate(previous, current, elapsed_fraction) <= limit_per_window
    if not allowed:
        # A rejected request does not use up allowance.
        conn.execute("UPDATE rate_limits SET count = count - 1 WHERE bucket = ? AND win = ?",
                     (bucket, win))
    conn.execute("DELETE FROM rate_limits WHERE win < ?", (win - KEEP_WINDOWS,))
    return allowed
