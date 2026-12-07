"""HTTP partner adapter specifics: timeouts, bad replies, callback translation, config (A2)."""
import pytest

from pivaan.adapters.http_psp import HTTPPartnerAdapter, UnmappableEvent, translate_callback
from pivaan.adapters.stub_partner import StubPartner
from pivaan.config import ConfigError, load_settings
from pivaan.psp import PermanentPSPError, TransientPSPError


def start(stub):
    server = stub.serve()
    host, port = server.server_address
    return server, HTTPPartnerAdapter(f"http://{host}:{port}", timeout=0.3, send_simulator_hints=True, allow_private=True)


def test_timeout_is_transient():
    stub = StubPartner()
    server, a = start(stub)
    try:
        stub.timeout_next = 1
        stub.hold_seconds = 1.0
        with pytest.raises(TransientPSPError):
            a.create_payment("local-timeout")
    finally:
        server.shutdown()


def test_timeout_then_retry_creates_one_payment():
    """A timed-out create that the partner did process must not produce a second payment on retry."""
    stub = StubPartner()
    server, a = start(stub)
    try:
        ref = a.create_payment("local-retry")
        stub.timeout_next = 1
        stub.hold_seconds = 1.0
        with pytest.raises(TransientPSPError):
            a.create_payment("local-retry")
        assert a.create_payment("local-retry") == ref
        assert len(stub.payments) == 1
    finally:
        server.shutdown()


def test_server_error_and_non_json_are_transient():
    stub = StubPartner()
    server, a = start(stub)
    try:
        stub.http_500_next = 1
        with pytest.raises(TransientPSPError):
            a.create_payment("local-500")
        stub.non_json_next = 1
        with pytest.raises(TransientPSPError):
            a.create_payment("local-html")
    finally:
        server.shutdown()


def test_redirect_is_permanent_not_followed():
    stub = StubPartner()
    server, a = start(stub)
    try:
        stub.redirect_next = 1
        with pytest.raises(PermanentPSPError):
            a.create_payment("local-302")
    finally:
        server.shutdown()


def test_connection_refused_is_transient():
    a = HTTPPartnerAdapter("http://127.0.0.1:1", timeout=0.5, allow_private=True)
    with pytest.raises(TransientPSPError):
        a.get_status("X")


def test_missing_fields_in_reply_are_permanent():
    stub = StubPartner()
    server, a = start(stub)
    try:
        ref = a.create_payment("local-shape")
        stub.status = lambda r: (200, {"status_but_wrong_name": "COMPLETED"})
        with pytest.raises(PermanentPSPError):
            a.get_status(ref)
    finally:
        server.shutdown()


def test_unknown_partner_state_is_refused_not_guessed():
    stub = StubPartner()
    server, a = start(stub)
    try:
        ref = a.create_payment("local-odd")
        stub.payments[ref]["state"] = "SOMETHING_NEW"
        with pytest.raises(PermanentPSPError):
            a.get_status(ref)
    finally:
        server.shutdown()


def test_adapter_rejects_non_http_urls():
    with pytest.raises(ValueError):
        HTTPPartnerAdapter("ftp://example.com")


def test_callback_translation_maps_states():
    doc = translate_callback({"id": "e1", "payment_ref": "R1", "state": "COMPLETED"})
    assert doc == {"event_id": "e1", "type": "payment.status",
                   "data": {"psp_ref": "R1", "status": "SUCCESS"}}


@pytest.mark.parametrize("payload", [
    {"id": "e2", "payment_ref": "R2", "state": "NEW_THING"},
    {"id": "", "payment_ref": "R2", "state": "COMPLETED"},
    {"payment_ref": "R2", "state": "COMPLETED"},
    {"id": "e3", "payment_ref": "", "state": "COMPLETED"},
])
def test_unmappable_callbacks_are_refused(payload):
    with pytest.raises(UnmappableEvent):
        translate_callback(payload)


def test_config_accepts_partner_settings_in_development():
    s = load_settings({"PIVAAN_PARTNER_URL": "http://127.0.0.1:9099"})
    assert s.partner_url == "http://127.0.0.1:9099" and s.partner_timeout_seconds == 5.0


def test_config_rejects_bad_partner_url():
    with pytest.raises(ConfigError):
        load_settings({"PIVAAN_PARTNER_URL": "ftp://x"})


def test_production_requires_https_partner():
    prod = {"PIVAAN_ENV": "production", "PIVAAN_SIMULATOR": "0", "PIVAAN_TOKEN_SECRET": "x" * 40,
            "PIVAAN_DATABASE_URL": "postgresql://u:p@db/pivaan", "PIVAAN_WEBHOOK_SECRET": "w" * 40,
            "PIVAAN_CLOCK": "system", "PIVAAN_PARTNER_URL": "http://partner.internal",
            "PIVAAN_PARTNER_API_KEY": "k" * 20}
    with pytest.raises(ConfigError):
        load_settings(prod)
    assert load_settings({**prod, "PIVAAN_PARTNER_URL": "https://partner.example"}).partner_url
