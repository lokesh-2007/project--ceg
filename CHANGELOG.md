# Changelog

## 2.2.0: ready for a partner sandbox (engineering track)

- Partner adapter contract suite (`tests/contract/`): seven checks any adapter must pass. Runs against
  the simulator and the HTTP stub.
- HTTP partner adapter (`pivaan/adapters/http_partner.py`, stdlib only). Maps timeouts, resets and 5xx to
  transient errors, and 4xx to permanent ones.
- Local stub partner (`pivaan/adapters/stub_partner.py`) with controllable timeouts, lost replies and outages.
- Chaos scenarios 9 and 10: partner timeouts and lost replies over HTTP; out-of-order partner callbacks.
- Rate limiting changed from fixed to sliding window. Bursts across a window boundary can no longer
  exceed the limit. Existing tests updated; a 61-second wait no longer frees a full quota.
- Thresholds configurable: retap window, payer velocity window and limit (`PIVAAN_RETAP_WINDOW_SECONDS`,
  `PIVAAN_RISK_WINDOW_SECONDS`, `PIVAAN_RISK_MAX_PAYMENTS`). Defaults unchanged. Documented in RUNBOOK section 13.
- Daily stale-intent report: `scripts/stale_intents_report.py` and `GET /api/intents/stale.csv`.
- CI: the Docker job now starts the compose stack (PostgreSQL and app), waits for healthy, and runs
  `scripts/smoke.sh`. Runs the chaos suite in CI.
- Fix: `docker-compose.yml` did not set `PIVAAN_WEBHOOK_SECRET`, so production refused to start.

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
