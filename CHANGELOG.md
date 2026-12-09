# Changelog

## 2.10.0 (in progress): audit anchoring, unreleased

- `pivaan/audit_anchor.py`: publish signed chain anchors to an append-only file outside the database; check them against the live chain. Detects full rewrites the chain alone misses. Refuses to anchor a broken chain.
- `scripts/audit_anchor.py publish|check` for scheduled use. RUNBOOK section 16.
- Tests: `tests/test_audit_anchor.py` (7 tests, including the full-rewrite attack, which the anchor catches and the chain does not).

## 2.9.0 (in progress): action gates, audit head signing, unreleased

- Reversals accepted by a partner but unconfirmed (PENDING) are never re-requested, and no escalation is filed for their payments. Prevents a double refund if a partner does not honour idempotency keys. Tests: `tests/test_action_gates.py` (4 tests, one verified by mutation).
- New metric `pivaan_reversals_in_flight` and alert `PivaanReversalStuckInFlight` (2 hours). RUNBOOK section 15.
- Audit head signing: `audit.sign_head` and `audit.verify_head` (HMAC over the chain head, secret held outside the database). Detects a full chain rewrite that the chain alone cannot. Tests: `tests/test_audit_integrity.py` (5 tests).
- Test totals: 183 distinct non-FastAPI tests pass, plus one FastAPI-only test not run here. `test_hardening.py` was not changed (it imports FastAPI and cannot run in this sandbox).

## 2.6.0 (in progress): CI health, fail-closed deployment, unreleased

- CI now runs `scripts/chaos.py`, checks alert rules with pinned `promtool`, and smoke-tests the compose stack against `/api/health`.
- Every CI job has a timeout. Workflow permissions reduced to `contents: read`.
- `docker-compose.yml` now requires the webhook secret, partner URL and partner API key, so it fails closed. Before this it would refuse to start on `docker compose up`.
- `docker-compose.ci.yml`: development overlay for smoke tests only.
- Tests: `tests/test_ci.py` (9 tests) enforces these properties.
- Corrected HANDOFF-2.5: PostgreSQL tests use embedded `pgserver`, not an environment variable.

## 2.5.0 (in progress): observability and audit hygiene, unreleased

- Prometheus rendering moved to `pivaan/metrics.py`. Now exports `pivaan_compensation_owed_paise` and `pivaan_findings_open`, which were computed but never exported.
- Alert rules and runbook section 10 are checked against the exported names by tests. Informational metrics are documented in RUNBOOK section 10.
- Audit payload strings are redacted before storage, so secrets in exception text cannot be written to the permanent audit chain.
- Tests: `tests/test_observability.py` (8 tests). Earlier totals in this changelog and in HANDOFF-2.4 and 2.5 double-counted some files; the distinct count at 2.6 is 174 passing (non-FastAPI) with one FastAPI-only test not run here.

## 2.4.0 (in progress): security hardening, unreleased

- Log redaction for API keys, bearer tokens, secret values, UPI payer addresses and account-like numbers, in messages and tracebacks.
- API key rotation (`auth.rotate_key`), key format check before lookup, and `auth.fingerprint` for safe logging.
- Partner URL guard against SSRF: credentials, metadata hosts, link-local and reserved addresses always refused; loopback and private refused unless `PIVAAN_PARTNER_ALLOW_PRIVATE=1` (never in production).
- Partner replies capped at 64 KB.
- Production now requires `PIVAAN_PARTNER_API_KEY` when a partner URL is set, and refuses the private-address override.
- Tests: `tests/test_security.py` (31 tests). Updated two adapter tests for the new URL rules.
- Not in this release: service.py decomposition, api.py validation and error shape, lease fencing and migration safety review. See HANDOFF-2.4.md.

## 2.2.0 (in progress): engineering track, unreleased

- Rate limiting moved from fixed one-minute windows to a sliding-window counter. Removes the edge burst (A9). Same table, no migration.
- Partner webhooks: a stored terminal status is no longer overwritten by a late or contradictory event. Stale events are recorded as `out_of_order` or `conflict`, audited, counted in metrics, and not applied. This is a money-path behaviour change; tests fail on 2.1.0.
- HTTP partner adapter (`pivaan/adapters/http_psp.py`) with transient vs permanent error classification, a no-redirect policy, and callback translation that refuses unmapped states. Reference wire format only; not yet wired into config or the service, and not run against any partner.
- Partner config: `PIVAAN_PARTNER_URL`, `PIVAAN_PARTNER_API_KEY`, `PIVAAN_PARTNER_TIMEOUT_SECONDS`. Production requires https. `create_app` uses the HTTP adapter when a URL is set.
- Local stub partner (`pivaan/adapters/stub_partner.py`) with timeout, 5xx, non-JSON and redirect fault switches.
- Contract suite (`tests/contract/`) run against SimulatedPSP and the stub-backed HTTP adapter.
- Fix: a REVERSED callback arriving before FAILED no longer leaves a case stuck in PENDING. The debit is inferred (found by the new chaos scenario).
- New chaos scenario: out-of-order and duplicate partner callbacks (9 scenarios total).
- New tests: `test_ratelimit.py`, `test_webhook_ordering.py`, `test_adapter.py`, `tests/contract/test_contract.py`.

## 2.1.0: operational hardening and handoff

- API rate limiting per key, counters shared across replicas (migration 7)
- Keyset pagination for case lists, with opaque cursors
- Request body limits (64 KB; 6 MB for reconciliation uploads)
- Security headers on every response; generic 500 responses with request IDs
- Handoff documentation (`HANDOFF.md`)

## 2.0.x: core logic and safety (this line of work)

- Intent-then-confirm payment creation; partner create idempotent on payment ID (migration 4)
- Database-backed circuit breaker shared by all replicas, atomic half-open probe
- Two-person resume of automation; pause is immediate (migration 4)
- Signed webhook intake with replay protection and deduplication (migration 5)
- Prometheus metrics; chaos scenario runner (8 scenarios)
- Idempotency fingerprints: reused keys with different content return 409 (migration 6)
- Compensation ledger (owed, then credited with a reference); complaint withdrawal on late reversal
- Reconciliation findings workflow with resolution notes
- Ops void of unconfirmed intents, requiring an evidence note
- Retention redaction of payer tokens on closed cases
- Customer-facing messages reflecting how a case ended
- Leases with `FOR UPDATE SKIP LOCKED` for multi-replica sweeping
- Kill switch, merchant daily reversal cap, invariant checks
- Production refuses to start without a partner adapter, real clock, or strong secrets
- Versioned migrations (1 to 7) on SQLite and PostgreSQL

## 2.0.0: first product baseline

- Case state machine, RBI reversal windows, decision gates, audit chain
- API keys with merchant and ops roles, tenant isolation
- Docker, compose (app plus PostgreSQL), CI pipeline
