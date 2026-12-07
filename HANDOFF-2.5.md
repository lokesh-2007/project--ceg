# Pi Vaani: Handoff after 2.5 (observability and audit hygiene)

Baseline: our working copy after 2.4. The uploaded `pivaan-v2-2.5-wip.zip` was not present, so this stage started from our
own copy, which contains every 2.4 change. Read HANDOFF-2.4.md first. Nothing here is released.

## 1. What changed

| Area | Change | Verified how |
|---|---|---|
| Metrics | rendering moved to `pivaan/metrics.py`; exports the two gauges missing since 2.1 | `test_observability.py` |
| Alerts vs code | tests fail if an alert or runbook names an unexported metric, or an exported metric is neither alerted nor documented | `test_observability.py` |
| Runbook | informational metrics documented in section 10 | `test_observability.py` |
| Audit | string values redacted before storage; chain still verifies | `test_observability.py` |

Verified here with the stand-in runner (not pytest): 174 distinct tests pass across all non-FastAPI files, and chaos is 9/9. (An earlier figure of 239 double-counted files and is withdrawn.)
One test fails only because FastAPI is not installed here (`test_production_refuses_to_start_without_a_partner_adapter`).

Reviewed and left unchanged: `complaints.py` (no payer identifiers beyond the case reference), `ratelimit.py` (tested in 2.2),
`webhooks.verify_and_parse` (already constant-time, with timestamp window and tests pinned in 2.4).

## 2. Not done in 2.5, with reasons

- **service.py decomposition.** Still deferred. It needs the full gate green first: pytest on SQLite and PostgreSQL 16 and the
  FastAPI tests. Those cannot run in this sandbox.
- **api.py validation, error shape, idempotency on every mutating route.** Needs FastAPI tests.
- **Lease fencing and migration rollback (A10).** Needs PostgreSQL concurrency runs.
- **safety.py review.** Read at a high level only; no changes made.
- **CI workflow.** Not changed and not run.
- **Metric types.** `pivaan_webhooks_total` is a database count exposed as a gauge. Prometheus `increase()` alerts depend on
  the rows never being deleted. Confirm with retention (B3) before relying on the alerts.

## 3. Open risks

1. The full gate has never run on this codebase in a networked environment. 2.2 through 2.5 are unverified in CI.
2. The FastAPI-only tests (`test_api.py`, `test_webhooks.py`, `test_hardening.py`, `test_auth.py`, the config test) have not run
   since the 2.2 changes, including the sliding-window expectation edit in `test_hardening.py`.
3. The alert rule `PivaanWebhookOutOfOrder` threshold (more than 10 per hour) is a guess until real traffic is seen.

## 4. Exact verification commands (run in CI or any networked environment)

```bash
pip install -r requirements-dev.txt
PYTHONPATH=. pytest -q                      # all tests, SQLite
PYTHONPATH=. pytest -q                  # PostgreSQL variants run automatically via the embedded pgserver package
PYTHONPATH=. python scripts/chaos.py        # must report 9/9 scenarios passing
python scripts/demo.py
promtool check rules ops/alerts.yml         # needs promtool installed
docker compose -f docker-compose.yml -f docker-compose.ci.yml up -d --wait && curl -fsS localhost:8000/api/health
```

Correction (2.6): the PostgreSQL tests use the embedded `pgserver` package, not an environment variable. The earlier template was wrong.

## 5. Next stage, in order

1. Run section 4 in a networked environment. Fix failures before merging any 2.2 to 2.5 work.
2. api.py: one error shape, validation on mutating routes, idempotency keys required on payment creation and reversal.
3. service.py decomposition into transition, decision and reconciliation modules, with the chaos suite green before and after each step.
4. A10 migration rollback and lease fencing, verified on PostgreSQL 16.
5. Confirm `pivaan_webhooks_total` row retention with compliance (B3) and adjust the alerts if needed.

## 6. Do not

- Do not split `service.py` before the full gate is green.
- Do not relax the audit redaction or the SSRF guard to make a test pass.
- Do not treat the stand-in runner as a substitute for pytest.
