import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pivaan.clock import ManualClock  # noqa: E402
from pivaan.db import connect  # noqa: E402
from pivaan.psp import SimulatedPSP  # noqa: E402
from pivaan.resilience import CircuitBreaker  # noqa: E402
from pivaan.service import PivaanService  # noqa: E402


@pytest.fixture(scope="session")
def pg_url(tmp_path_factory):
    """Embedded PostgreSQL for the test session. Skips if pgserver is unavailable."""
    try:
        import pgserver
    except ImportError:
        pytest.skip("pgserver not installed; PostgreSQL tests skipped")
    server = pgserver.get_server(str(tmp_path_factory.mktemp("pgdata")), cleanup_mode="stop")
    yield server.get_uri()
    server.cleanup()


def _reset_postgres(url: str) -> None:
    import psycopg
    with psycopg.connect(url, autocommit=True) as c:
        c.execute("DROP SCHEMA public CASCADE")
        c.execute("CREATE SCHEMA public")


@pytest.fixture(params=["sqlite", "postgres"])
def database_url(request, pg_url):
    if request.param == "sqlite":
        return ":memory:"
    _reset_postgres(pg_url)
    return pg_url


@pytest.fixture
def clock():
    return ManualClock()


@pytest.fixture
def psp():
    return SimulatedPSP()


@pytest.fixture
def svc(clock, psp, database_url):
    # reset_timeout=0 lets the breaker probe immediately in tests; sleep is a no-op.
    breaker = CircuitBreaker("partner", failure_threshold=3, reset_timeout=0)
    return PivaanService(connect(database_url), psp, clock, breaker=breaker,
                         gateway_sleep=lambda _s: None)


def make_payment(svc, n=0, *, vpa="ravi@upi", merchant="chai-07", amount=4000,
                 kind="MERCHANT", outcome="success", mode="ok"):
    return svc.create_payment(idem_key=f"test-key-{n:04d}", payer_vpa=vpa, merchant_id=merchant,
                              amount_paise=amount, kind=kind, sim_outcome=outcome,
                              sim_reversal_mode=mode)
