# Changelog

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
