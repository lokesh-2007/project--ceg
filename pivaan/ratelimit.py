"""Sliding-window rate limiting (weighted two-window approximation), counters in the database.

Fixed windows allow a burst of up to 2x the limit across a window boundary. This estimates the
last-60-seconds count as: previous_window_count * (fraction of previous window still inside
the last 60 s) + current_window_count. Error is bounded by one window's count and only in the
permissive direction for a fraction of one window, which is far tighter than a fixed window.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

WINDOW_SECONDS = 60
KEEP_WINDOWS = 5


def hit(conn: Any, bucket: str, now: datetime, limit_per_window: int) -> bool:
    """Count one request. Returns False if the sliding estimate exceeds the limit."""
    ts = now.timestamp()
    win = int(ts) // WINDOW_SECONDS
    elapsed = (ts - win * WINDOW_SECONDS) / WINDOW_SECONDS          # 0..1 into current window
    row = conn.execute(
        """INSERT INTO rate_limits(bucket, win, count) VALUES (?,?,1)
           ON CONFLICT(bucket, win) DO UPDATE SET count = rate_limits.count + 1
           RETURNING count""",
        (bucket, win)).fetchone()
    prev = conn.execute("SELECT count FROM rate_limits WHERE bucket=? AND win=?",
                        (bucket, win - 1)).fetchone()
    previous = int(prev["count"]) if prev else 0
    estimate = previous * (1.0 - elapsed) + int(row["count"])
    conn.execute("DELETE FROM rate_limits WHERE win < ?", (win - KEEP_WINDOWS,))
    return estimate <= limit_per_window
