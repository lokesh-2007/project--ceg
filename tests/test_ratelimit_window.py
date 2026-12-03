"""Sliding-window rate limit behaviour. Runs without the HTTP layer."""
from datetime import datetime, timedelta

from pivaan import ratelimit
from pivaan.clock import IST
from pivaan.db import connect


def _at(seconds_into_minute: float) -> datetime:
    # Window boundaries are epoch-aligned; pick a minute start and offset from it.
    base = datetime(2026, 12, 2, 10, 0, 0, tzinfo=IST)
    return base + timedelta(seconds=seconds_into_minute)


def test_no_burst_across_a_window_boundary(database_url):
    """The fixed-window bug: 5 requests at the end of one window and 5 at the start of the next
    would all pass with a limit of 5 per minute. The sliding window must refuse the second batch."""
    conn = connect(database_url)
    limit = 5
    ts_end = _at(59.0)
    end_batch = [ratelimit.hit(conn, "key:burst", ts_end, limit) for _ in range(5)]
    assert end_batch == [True] * 5
    start_next = _at(60.5)   # 1.5 s into the next window
    allowed = sum(ratelimit.hit(conn, "key:burst", start_next, limit) for _ in range(5))
    assert allowed == 0, "previous window's requests must still count right after the boundary"


def test_quota_frees_up_gradually_as_the_old_window_ages(database_url):
    conn = connect(database_url)
    limit = 10
    for _ in range(10):
        assert ratelimit.hit(conn, "key:gradual", _at(0.0), limit)
    assert ratelimit.hit(conn, "key:gradual", _at(0.0), limit) is False
    # Halfway through the next window the old count is weighted by 0.5, so about 5 slots are free.
    allowed = sum(ratelimit.hit(conn, "key:gradual", _at(90.0), limit) for _ in range(10))
    assert 4 <= allowed <= 6


def test_full_window_later_the_bucket_is_clear(database_url):
    conn = connect(database_url)
    for _ in range(3):
        ratelimit.hit(conn, "key:clear", _at(0.0), 3)
    assert ratelimit.hit(conn, "key:clear", _at(0.0), 3) is False
    assert ratelimit.hit(conn, "key:clear", _at(121.0), 3) is True


def test_buckets_are_independent(database_url):
    conn = connect(database_url)
    for _ in range(2):
        assert ratelimit.hit(conn, "key:a", _at(0.0), 2)
    assert ratelimit.hit(conn, "key:a", _at(0.0), 2) is False
    assert ratelimit.hit(conn, "key:b", _at(0.0), 2) is True
