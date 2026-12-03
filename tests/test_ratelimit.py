"""Sliding-window rate limiter (A9). Runs on SQLite and PostgreSQL via the database_url fixture."""
from datetime import datetime, timedelta

from pivaan import ratelimit
from pivaan.clock import IST
from pivaan.db import connect

LIMIT = 10


def at(second_offset: float) -> datetime:
    return datetime(2026, 11, 27, 10, 0, 0, tzinfo=IST) + timedelta(seconds=second_offset)


def burst(conn, bucket, when, n, limit=LIMIT):
    return sum(1 for _ in range(n) if ratelimit.hit(conn, bucket, when, limit))


def test_edge_burst_is_not_doubled(database_url):
    """The known 2.1 weakness: a full allowance at :59 and another at :00 of the next window."""
    conn = connect(database_url)
    assert burst(conn, "k", at(59), 10) == 10          # whole allowance, end of window
    assert burst(conn, "k", at(60), 10) == 0           # fixed windows allowed 10 more here
    assert burst(conn, "k", at(61), 10) == 0


def test_allowance_returns_gradually(database_url):
    conn = connect(database_url)
    assert burst(conn, "k", at(59), 10) == 10
    # Half way through the next window, about half the previous window still counts.
    assert burst(conn, "k", at(90), 10) == 5


def test_full_allowance_after_two_quiet_windows(database_url):
    conn = connect(database_url)
    assert burst(conn, "k", at(59), 10) == 10
    assert burst(conn, "k", at(125), 10) == 10


def test_rejected_requests_do_not_extend_the_block(database_url):
    conn = connect(database_url)
    assert burst(conn, "k", at(10), 10) == 10
    assert burst(conn, "k", at(11), 500) == 0          # a client hammering while blocked
    count = conn.execute("SELECT count FROM rate_limits WHERE bucket='k'").fetchone()["count"]
    assert count == 10                                  # the 500 rejections were not recorded
    assert burst(conn, "k", at(125), 10) == 10          # and it recovers on schedule


def test_steady_traffic_under_the_limit_is_never_blocked(database_url):
    conn = connect(database_url)
    for minute in range(10):
        for i in range(5):                              # 5 per minute against a limit of 10
            assert ratelimit.hit(conn, "k", at(minute * 60 + i * 12), LIMIT)


def test_buckets_are_independent(database_url):
    conn = connect(database_url)
    assert burst(conn, "a", at(5), 10) == 10
    assert burst(conn, "b", at(5), 10) == 10


def test_old_windows_are_cleaned_up(database_url):
    conn = connect(database_url)
    ratelimit.hit(conn, "k", at(0), LIMIT)
    ratelimit.hit(conn, "k", at(60 * 20), LIMIT)
    wins = [r["win"] for r in conn.execute("SELECT win FROM rate_limits WHERE bucket='k'").fetchall()]
    assert len(wins) == 1


def test_estimate_formula():
    assert ratelimit.estimate(10, 0, 0.0) == 10
    assert ratelimit.estimate(10, 4, 0.5) == 9
    assert ratelimit.estimate(0, 7, 0.9) == 7
