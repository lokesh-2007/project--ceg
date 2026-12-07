# Pi Vaani: Handoff after 2.4 (security hardening, partial)

Baseline: the 2.2/2.3 working copy. The uploaded `v2.4-wip` archive was not present, so this stage started from our own
working copy. Read HANDOFF-2.2.md and HANDOFF-2.3-PROPOSAL.md first. Nothing here is released.

## 1. What changed and is verified here

| Area | Change | Verified how |
|---|---|---|
| Logging | `redact()` on messages and tracebacks | `test_security.py` (5 tests) |
| Auth | `rotate_key`, key format check, `fingerprint` | `test_security.py` (6 tests) |
| Partner URL (SSRF) | refuse credentials, metadata, link-local; private only with explicit flag | `test_security.py` (9 tests) |
| Partner reply | 64 KB cap | `test_security.py` (1 test) |
| Config | production requires partner API key; refuses private override | `test_security.py` (2 tests) |
| Webhooks | replay, tamper, wrong secret and timestamp-shift checks (existing behaviour, now pinned by tests) | `test_security.py` (5 tests) |

Verified here with the stand-in runner (not pytest): 231 tests pass across all non-FastAPI files, and chaos is 9/9.
One test fails only because FastAPI is not installed in this sandbox (`test_production_refuses_to_start_without_a_partner_adapter`).

## 2. What is NOT done in 2.4 (be explicit about this)

The brief asked for more than was safe to finish without a working test environment. Deferred, with reasons:

- **service.py decomposition** into orchestration, transitions, decision/rules and reconciliation. It sits on the money
  path and 2.2 has not yet passed its full gate. Splitting it now would mean changing code that cannot be fully tested here.
- **api.py validation, consistent error shapes, idempotency enforcement on every mutating route, rate-limit coverage
  review.** All of this needs FastAPI tests. Not attempted.
- **complaints.py and safety.py input validation.** Not reviewed in depth in this stage.
- **Lease fencing and migration safety** in `db.py`, `migrations.py`, `resilience.py`. Needs PostgreSQL 16 runs to
  verify concurrency changes. Not attempted.
- **CI.** `.github/workflows/ci.yml` was not changed and has not been run.
- **Contract suite** was not extended with new webhook contract cases.
- **Metric export gap** from 2.3 (compensation and findings metrics not on `/api/metrics`) remains.

## 3. Decisions for the next lead

1. Confirm the SSRF policy. Loopback and private addresses are refused by default. Egress policy must also block private
   DNS answers, because the application does not resolve hostnames.
2. Confirm 64 KB is enough for every partner reply shape. Raise only with a reason.
3. Confirm rotation procedure in RUNBOOK section 12 is acceptable to ops.

## 4. Next stage, in order

1. Run the full gate in a networked environment: `PYTHONPATH=. pytest -q`, PostgreSQL 16 runs, `scripts/chaos.py`,
   `scripts/demo.py`, and the Docker smoke test. Fix failures before any new work merges.
2. Fix the FastAPI-only test failure by running in CI with dependencies.
3. api.py: one error shape across routes, request validation on every mutating route, idempotency keys required on
   payment creation and reversal, and a review of which routes the rate limiter covers.
4. service.py decomposition, with the chaos suite and all tests green before and after each extraction. Keep
   `stub_partner.py` and the public service interface unchanged.
5. Lease fencing and migration rollback (A10) reviewed against PostgreSQL concurrency tests.

## 5. Do not

- Do not start the service.py split without a green full gate first.
- Do not loosen the SSRF guard or the production checks to make a test pass.
- Do not treat the stand-in runner as evidence. It is not pytest and cannot run FastAPI tests.
