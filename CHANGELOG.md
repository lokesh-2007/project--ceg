# Changelog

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
