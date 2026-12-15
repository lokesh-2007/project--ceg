# Changelog

## 2.4.2-rc1: performance

- Indexes on case-keyed tables and on the case cursor (migration 9). Case detail about 10 times faster at 20,000 payments.
- Metrics scrape verifies the audit chain incrementally from a checkpoint, not in full. At 80,000 payments a scrape drops
  from about 250 ms of audit verification to about 76 ms in total. Full verification remains available.
- `scripts/bench.py` benchmarks hot paths. `docs/PERFORMANCE.md` records results and known scaling limits.


## 2.4.1-rc1: consoles verified in a DOM

- `scripts/ui_check.py` runs both consoles in jsdom against a live staging server (15 checks). Verified: the
  operations console boots, its buttons change server state, and the merchant console never shows internal states.
- `tests/ui/browser_check.js` is the check itself. Requires Node 18+ and `npm install` in `tests/ui`.

## 2.4.0-rc1: deployment readiness

- New `staging` environment: PostgreSQL, strong secrets, real clock; simulator permitted for testers.
  Production rules are unchanged and stricter.
- Pinned runtime lock file `requirements.lock`; Dockerfile builds from it, runs as non-root, has a health check,
  and bakes in no secrets.
- Deployment templates `deploy/env.staging.example` and `deploy/env.production.example` (production marked blocked).
- Compose file now runs the application against PostgreSQL with `env_file`.
- Logical backup and verified restore tool `scripts/backup_db.py`; restores only into databases named `scratch*`.
- Post-deploy smoke test `scripts/smoke.py` (11 checks).
- `/api/health` reports the environment.
- `docs/DEPLOYMENT.md`: staging steps, upgrade steps, and the twelve production gates with current status.

Verified in this build: staging start on PostgreSQL, smoke test 11/11, backup and restore into scratch with audit chain
intact, production refusal without a partner adapter, 199 tests, 8 chaos scenarios.
Not verified: Docker build (no container runtime here), browser behaviour of the consoles, any real partner.

## 2.3.0-rc1: consoles, alerts, preflight, recovery procedures

- Operations console at `/ops`: cases with cursor paging, case detail with timeline and gates, approvals,
  automation pause and two-person resume, intent voids, compensation credits, reconciliation findings, metrics.
- Merchant console at `/merchant`: own payments only, plain-language status and updates. Merchants no longer
  receive gates, actions, complaint text, internal state names, or compensation.
- Strict content security policy: no inline script or style, no inline event handlers. Delegated actions via `data-act`.
- Closed cases record how they ended (migration 8), so lists show Completed or Refunded, not Closed.
- Prometheus alert rules in `ops/alerts.yml`, cross-checked against exported metrics by tests.
- Preflight script `scripts/preflight.py` for production deployments; read-only; refuses without partner adapter,
  legal sign-off, and confirmed retention period.
- Migration catalogue and recovery procedure in `docs/MIGRATIONS.md`.
- Metrics now export zero-valued webhook labels and compensation and findings gauges.
- Fixed: a merchant could see internal decision detail; compensation was visible to merchants; inline handlers would
  have broken under the strict policy.

NOT in this release: partner adapter, sandbox verification, verified Docker build, legal sign-off, penetration test.

## 2.2.0-alpha: phase 1 and 2 of HANDOFF-NEXT.md

- Sliding-window rate limit replaces fixed windows (A9). Boundary bursts are blocked; recovery takes two windows.
- Partner adapter contract suite, run against SimulatedPSP and a new StubPartnerAdapter (A1, A2).
- Stub partner with scripted faults: lost replies after processing, stale pending status, late reversal (A2).
- Fault-behaviour tests through the full service (A2).
- Threshold registry in code, generated doc in docs/THRESHOLDS.md (A7).
- Stale-intent CSV export for ops (A8).
- CI gains a chaos step and a Docker smoke job. The Docker job is NOT yet verified (A3).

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
