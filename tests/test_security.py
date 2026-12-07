"""Security hardening (2.4): log redaction, key rotation, SSRF guard, reply size cap, production checks."""
import hashlib
import logging

import pytest

from pivaan import auth
from pivaan.adapters.http_psp import HTTPPartnerAdapter, MAX_REPLY_BYTES, check_partner_url
from pivaan.adapters.stub_partner import StubPartner
from pivaan.config import ConfigError, load_settings
from pivaan.db import connect
from pivaan.logging_setup import JsonFormatter, redact
from pivaan.psp import PermanentPSPError
from pivaan.webhooks import BadSignature, StaleTimestamp, sign, verify_and_parse


# ---- redaction --------------------------------------------------------------------------

def test_redacts_api_keys_bearer_tokens_and_vpas():
    text = "auth failed for pvk_AbCdEf0123456789XyZ and Bearer abc.def-123 payer ravi@upi"
    out = redact(text)
    assert "pvk_AbCd" not in out and "abc.def-123" not in out and "ravi@upi" not in out
    assert "[REDACTED_API_KEY]" in out and "[REDACTED_VPA]" in out


def test_redacts_secret_assignments_and_account_numbers():
    out = redact('headers signature=deadbeef42 token: "s3cr3t" account 123456789012')
    assert "deadbeef42" not in out and "s3cr3t" not in out and "123456789012" not in out


def test_log_formatter_redacts_message_and_traceback():
    fmt = JsonFormatter()
    try:
        raise RuntimeError("partner said Bearer tok.en-9 for pvk_ZZZZZZZZZZZZZZZZZZZZZZ")
    except RuntimeError:
        record = logging.LogRecord("t", logging.ERROR, __file__, 1, "key pvk_QQQQQQQQQQQQQQQQQQQQQQ rejected",
                                   None, sys_exc_info())
    line = fmt.format(record)
    assert "QQQQQQQQ" not in line and "tok.en-9" not in line and "ZZZZZZZZ" not in line


def sys_exc_info():
    import sys
    return sys.exc_info()


def test_redaction_leaves_ordinary_text_alone():
    assert redact("case 42 moved to STUCK") == "case 42 moved to STUCK"


# ---- key rotation and input checks ------------------------------------------------------

def test_rotation_issues_new_key_and_revokes_old(database_url):
    conn = connect(database_url)
    old = auth.create_key(conn, name="ops-1", role="ops")
    new = auth.rotate_key(conn, old)
    assert new != old
    assert auth.lookup(conn, old) is None
    p = auth.lookup(conn, new)
    assert p and p.role == "ops" and p.name == "ops-1"


def test_rotation_keeps_merchant_scope(database_url):
    conn = connect(database_url)
    old = auth.create_key(conn, name="m", role="merchant", merchant_id="chai-07")
    new = auth.rotate_key(conn, old)
    assert auth.lookup(conn, new).merchant_id == "chai-07"


def test_rotating_an_unknown_key_fails(database_url):
    conn = connect(database_url)
    with pytest.raises(ValueError):
        auth.rotate_key(conn, "pvk_" + "x" * 30)


@pytest.mark.parametrize("bogus", ["", "not-a-key", "pvk_", None, "pvk_" + "a" * 400])
def test_malformed_keys_are_rejected_before_lookup(database_url, bogus):
    conn = connect(database_url)
    assert auth.lookup(conn, bogus) is None


def test_fingerprint_is_stable_and_not_the_key():
    key = "pvk_" + "k" * 32
    fp = auth.fingerprint(key)
    assert fp == hashlib.sha256(key.encode()).hexdigest()[:12]
    assert key not in fp


# ---- SSRF and partner URL guard --------------------------------------------------------

@pytest.mark.parametrize("url", [
    "https://user:pw@partner.example",
    "http://169.254.169.254/latest/meta-data",
    "http://metadata.google.internal/",
    "http://169.254.10.5/",
    "http://0.0.0.0:80/",
    "http://127.0.0.1:9099",
    "http://10.0.0.5/",
    "http://192.168.1.9/",
])
def test_dangerous_partner_urls_are_refused(url):
    with pytest.raises(ValueError):
        check_partner_url(url, allow_private=False)


def test_loopback_allowed_only_when_explicitly_enabled():
    check_partner_url("http://127.0.0.1:9099", allow_private=True)
    with pytest.raises(ValueError):
        HTTPPartnerAdapter("http://127.0.0.1:9099")


def test_public_partner_url_is_accepted():
    check_partner_url("https://partner.example.com/api", allow_private=False)


# ---- reply size cap ---------------------------------------------------------------------

def test_oversized_partner_reply_is_permanent():
    stub = StubPartner()
    server = stub.serve()
    host, port = server.server_address
    adapter = HTTPPartnerAdapter(f"http://{host}:{port}", timeout=2, allow_private=True)
    try:
        big = {"state": "COMPLETED", "pad": "x" * (MAX_REPLY_BYTES + 10)}
        stub.status = lambda ref: (200, big)
        ref = adapter.create_payment("local-big")
        with pytest.raises(PermanentPSPError):
            adapter.get_status(ref)
    finally:
        server.shutdown()


# ---- webhook replay and tamper checks ---------------------------------------------------

BODY = b'{"event_id":"e-1","type":"payment.status","data":{"psp_ref":"R1","status":"SUCCESS"}}'


def test_valid_signed_event_is_accepted():
    ts = 1_800_000_000
    ev = verify_and_parse("s" * 40, timestamp_header=str(ts), signature_header=sign("s" * 40, ts, BODY),
                          body=BODY, now_epoch=ts)
    assert ev.event_id == "e-1" and ev.status == "SUCCESS"


def test_tampered_body_is_rejected():
    ts = 1_800_000_000
    sig = sign("s" * 40, ts, BODY)
    with pytest.raises(BadSignature):
        verify_and_parse("s" * 40, timestamp_header=str(ts), signature_header=sig,
                         body=BODY.replace(b"SUCCESS", b"FAILED"), now_epoch=ts)


def test_replayed_old_event_is_rejected():
    ts = 1_800_000_000
    sig = sign("s" * 40, ts, BODY)
    with pytest.raises(StaleTimestamp):
        verify_and_parse("s" * 40, timestamp_header=str(ts), signature_header=sig,
                         body=BODY, now_epoch=ts + 3600)


def test_timestamp_moved_forward_breaks_signature():
    ts = 1_800_000_000
    sig = sign("s" * 40, ts, BODY)
    with pytest.raises(BadSignature):
        verify_and_parse("s" * 40, timestamp_header=str(ts + 1), signature_header=sig,
                         body=BODY, now_epoch=ts + 1)


def test_wrong_secret_is_rejected():
    ts = 1_800_000_000
    with pytest.raises(BadSignature):
        verify_and_parse("s" * 40, timestamp_header=str(ts),
                         signature_header=sign("x" * 40, ts, BODY), body=BODY, now_epoch=ts)


# ---- production configuration -----------------------------------------------------------

PROD = {"PIVAAN_ENV": "production", "PIVAAN_SIMULATOR": "0", "PIVAAN_TOKEN_SECRET": "t" * 40,
        "PIVAAN_DATABASE_URL": "postgresql://u:p@db/pivaan", "PIVAAN_WEBHOOK_SECRET": "w" * 40,
        "PIVAAN_CLOCK": "system", "PIVAAN_PARTNER_URL": "https://partner.example"}


def test_production_requires_partner_api_key():
    with pytest.raises(ConfigError):
        load_settings(PROD)
    assert load_settings({**PROD, "PIVAAN_PARTNER_API_KEY": "k" * 20}).partner_api_key


def test_production_refuses_private_partner_override():
    with pytest.raises(ConfigError):
        load_settings({**PROD, "PIVAAN_PARTNER_API_KEY": "k" * 20, "PIVAAN_PARTNER_ALLOW_PRIVATE": "1"})
