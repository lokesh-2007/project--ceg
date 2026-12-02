"""Fixed-window rate limiting with counters in the database, so every replica shares the count."""
from __future__ import annotations

from datetime import datetime
from typing import Any

WINDOW_SECONDS = 60
KEEP_WINDOWS = 5


def hit(conn: Any, bucket: str, now: datetime, limit_per_window: int) -> bool:
    """Count one request. Returns False once the bucket is over its limit for this window."""
    win = int(now.timestamp()) // WINDOW_SECONDS
    row = conn.execute(
        """INSERT INTO rate_limits(bucket, win, count) VALUES (?,?,1)
           ON CONFLICT(bucket, win) DO UPDATE SET count = rate_limits.count + 1
           RETURNING count""",
        (bucket, win)).fetchone()
    conn.execute("DELETE FROM rate_limits WHERE win < ?", (win - KEEP_WINDOWS,))
    return int(row["count"]) <= limit_per_window
