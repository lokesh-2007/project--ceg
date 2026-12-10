import base64

import pytest
from fastapi.testclient import TestClient

from pivaan import auth, ratelimit
from pivaan.api import create_app
from pivaan.clock import ManualClock
from pivaan.db import connect
from pivaan.psp import SimulatedPSP
from tests.conftest import make_payment


def client_for(tmp_path, rate=120, body=65_536):
    from pivaan.config import Settings
    settings = Settings(env="development", database_url=str(tmp_path / "h.db"), simulator=True,
                        sweep_seconds=0, token_secret="t" * 40, stuck_after_seconds=120,
                        merchant_reversal_cap=50, breaker_failures=3, breaker_reset_seconds=30,
                        webhook_secret="w" * 40, log_level="WARNING", rate_limit_per_minute=rate,
                        max_body_bytes=body)
    app = create_app(settings, db_path=str(tmp_path / "h.db"), sweep_seconds=0)
    return app, TestClient(app)


def test_rate_limit_blocks_after_the_window_quota(tmp_path):
    app, client = client_for(tmp_path, rate=5)
    ops = auth.create_key(app.state.service.conn, name="ops", role="ops")
    codes = [client.get("/api/cases", headers={"X-API-Key": ops}).status_code for _ in range(7)]
    assert codes[:5] == [200] * 5 and codes[5:] == [429, 429]


def test_rate_limit_is_per_key_and_resets_next_window(tmp_path):
    app, client = client_for(tmp_path, rate=3)
    conn = app.state.service.conn
    a = auth.create_key(conn, name="a", role="ops")
    b = auth.create_key(conn, name="b", role="ops")
    for _ in range(3):
        client.get("/api/cases", headers={"X-API-Key": a})
    assert client.get("/api/cases", headers={"X-API-Key": a}).status_code == 429
    assert client.get("/api/cases", headers={"X-API-Key": b}).status_code == 200
    # Sliding window: requests made at the start of a window keep most of their weight for
    # about one more window, so full recovery takes two windows.
    app.state.service.clock.advance(121)
    assert client.get("/api/cases", headers={"X-API-Key": a}).status_code == 200


def test_rate_limit_counter_is_shared_between_replicas(clock, database_url):
    shared = connect(database_url)
    other = shared if database_url == ":memory:" else connect(database_url)
    for _ in range(3):
        assert ratelimit.hit(shared, "key:x", clock.now(), 3)
    assert ratelimit.hit(other, "key:x", clock.now(), 3) is False


def test_cases_are_paginated_without_gaps_or_repeats(svc):
    for n in range(7):
        make_payment(svc, n=600 + n, outcome="success", merchant=f"pg{n}", amount=1000 + n)
    seen, cursor = [], None
    while True:
        page = svc.list_cases(limit=3, after=cursor)
        seen += [c["id"] for c in page["cases"]]
        if not page["next"]:
            break
        cursor = (page["next"]["created_at"], page["next"]["id"])
    assert len(seen) == 7 and len(set(seen)) == 7


def test_api_cursor_round_trip(tmp_path):
    app, client = client_for(tmp_path)
    conn = app.state.service.conn
    ops = auth.create_key(conn, name="ops", role="ops")
    for n in range(4):
        make_payment(app.state.service, n=700 + n, outcome="success", merchant=f"ac{n}", amount=500 + n)
    first = client.get("/api/cases?limit=2", headers={"X-API-Key": ops}).json()
    assert len(first["cases"]) == 2 and first["next_cursor"]
    second = client.get(f"/api/cases?limit=2&cursor={first['next_cursor']}", headers={"X-API-Key": ops}).json()
    ids1 = {c["id"] for c in first["cases"]}
    ids2 = {c["id"] for c in second["cases"]}
    assert ids1.isdisjoint(ids2) and len(ids1 | ids2) == 4
    assert client.get("/api/cases?cursor=%%%", headers={"X-API-Key": ops}).status_code == 422


def test_security_headers_are_set(tmp_path):
    _, client = client_for(tmp_path)
    r = client.get("/api/health")
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["X-Frame-Options"] == "DENY"
    assert "default-src 'self'" in r.headers["Content-Security-Policy"]
    assert r.headers["Cache-Control"] == "no-store"


def test_oversized_bodies_are_refused_before_processing(tmp_path):
    _, client = client_for(tmp_path, body=2048)
    r = client.post("/api/payments", content=b"x" * 5000, headers={"content-type": "application/json",
                                                                  "content-length": "5000"})
    assert r.status_code == 413


def test_unexpected_errors_return_no_internal_detail(tmp_path, monkeypatch):
    app, client = client_for(tmp_path)
    ops = auth.create_key(app.state.service.conn, name="ops", role="ops")
    def boom(**_kw):
        raise RuntimeError("secret database password is hunter2")
    monkeypatch.setattr(app.state.service, "list_cases", boom)
    client_safe = TestClient(app, raise_server_exceptions=False)
    r = client_safe.get("/api/cases", headers={"X-API-Key": ops})
    assert r.status_code == 500
    assert "hunter2" not in r.text and "RuntimeError" not in r.text
    assert r.json()["error"] == "internal error" and r.json()["request_id"]


def test_sliding_window_blocks_a_burst_split_across_a_window_boundary(clock, database_url):
    from pivaan.db import connect as _connect
    from datetime import timedelta
    conn = _connect(database_url)
    # 4 requests at the end of one window, then 4 at the start of the next: 8 within ~2 seconds.
    base = clock.now().replace(second=59, microsecond=0)
    results = []
    for offset in [0, 0, 0, 0, 1, 1, 1, 1]:
        results.append(ratelimit.hit(conn, "key:burst", base + timedelta(seconds=offset), 6))
    assert results[:6] == [True] * 6 and results[6:] == [False, False]
