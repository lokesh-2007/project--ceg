"""Sliding-window rate limiting with counters in the database, so every replica shares the count.

Algorithm (sliding-window counter): the estimate for "requests in the last WINDOW_SECONDS" is
    previous_window_count * (1 - elapsed_fraction_of_current_window) + current_window_count
A request is allowed while the estimate, including itself, is within the limit.

Compared with the old fixed window, a burst straddling a window boundary cannot exceed the
limit: the previous window's requests keep counting, weighted by how recent they are.
The estimate is approximate (it assumes requests in the previous window were evenly spread),
which is the standard trade-off for O(1) storage per bucket.

Uses the existing rate_limits(bucket, win, count) table, so no migration is needed.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

WINDOW_SECONDS = 60
KEEP_WINDOWS = 5   # windows kept for cleanup; only the previous window is read


def hit(conn: Any, bucket: str, now: datetime, limit_per_window: int) -> bool:
    """Count one request. Returns False once the sliding estimate exceeds the limit."""
    ts = now.timestamp()
    win = int(ts) // WINDOW_SECONDS
    elapsed = (ts - win * WINDOW_SECONDS) / WINDOW_SECONDS      # 0.0 .. 1.0 into this window
    row = conn.execute(
        """INSERT INTO rate_limits(bucket, win, count) VALUES (?,?,1)
           ON CONFLICT(bucket, win) DO UPDATE SET count = rate_limits.count + 1
           RETURNING count""",
        (bucket, win)).fetchone()
    prev = conn.execute("SELECT count FROM rate_limits WHERE bucket=? AND win=?",
                        (bucket, win - 1)).fetchone()
    conn.execute("DELETE FROM rate_limits WHERE win < ?", (win - KEEP_WINDOWS,))
    previous = int(prev["count"]) if prev else 0
    estimate = previous * (1.0 - elapsed) + int(row["count"])
    return estimate <= limit_per_window
