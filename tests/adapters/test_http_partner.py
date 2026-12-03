"""HTTP adapter behaviour against the local stub: timeouts, lost replies, outages, refused connections."""
import socket

import pytest

from pivaan.adapters.http_partner import HttpPSPAdapter
from pivaan.adapters.stub_partner import StubPartner
from pivaan.psp import PermanentPSPError, TransientPSPError


@pytest.fixture
def stub():
    s = StubPartner()
    s.url = s.start()
    yield s
    s.stop()


def test_slow_partner_times_out_as_transient(stub):
    stub.delay_seconds = 0.4
    adapter = HttpPSPAdapter(stub.url, timeout=0.05)
    with pytest.raises(TransientPSPError):
        adapter.create_payment("pay_slow", outcome="success")


def test_lost_reply_is_recovered_by_retry_without_a_second_payment(stub):
    stub.lose_next_creates = 1
    adapter = HttpPSPAdapter(stub.url, timeout=1.0)
    with pytest.raises(TransientPSPError):
        adapter.create_payment("pay_lost", outcome="success")       # created, reply dropped
    ref = adapter.create_payment("pay_lost", outcome="success")     # retry
    assert ref and len(stub.psp._payments) == 1


def test_http_503_is_transient_and_recovers(stub):
    stub.fail_next = 2
    adapter = HttpPSPAdapter(stub.url, timeout=1.0)
    for _ in range(2):
        with pytest.raises(TransientPSPError):
            adapter.create_payment("pay_503", outcome="success")
    assert adapter.create_payment("pay_503", outcome="success")


def test_refused_connection_is_transient():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]          # nothing listens on this port once the socket closes
    adapter = HttpPSPAdapter(f"http://127.0.0.1:{port}", timeout=0.5)
    with pytest.raises(TransientPSPError):
        adapter.get_status("anything")


def test_stub_rejects_malformed_create_as_permanent(stub):
    adapter = HttpPSPAdapter(stub.url, timeout=1.0)
    with pytest.raises(PermanentPSPError):
        adapter.create_payment("", outcome="success")                 # empty local_id -> HTTP 400
