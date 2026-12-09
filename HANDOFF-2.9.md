# Pi Vaani: Handoff after 2.9 (action gates, audit head signing)

Baseline: our working copy after 2.6 (the archive labelled `pivaan-v2-2.8-wip.zip`). The archive was not re-uploaded, so this
stage started from our own copy. Read HANDOFF-2.6.md first. Nothing here is released.

Version label: this output is named 2.9 because the input was labelled 2.8. `__version__` is still `2.1.0`, unchanged until release.

## 1. What changed

| Area | Change | Verified how |
|---|---|---|
| Double-refund guard | a reversal in flight (action PENDING) is never re-requested, and no escalation is filed for it | `tests/test_action_gates.py` (4 tests). Mutation check: removing the guard fails the test. |
| Metrics and alerts | `pivaan_reversals_in_flight`; alert `PivaanReversalStuckInFlight` after 2 h | `tests/test_observability.py` (names and alert references checked) |
| Audit integrity | `audit.sign_head` / `verify_head`: HMAC over the chain head, secret outside the database. Detects a full rewrite that the chain alone misses | `tests/test_audit_integrity.py` (5 tests, including the full-rewrite attack) |
| Docs | SAFETY (action gates, audit integrity), WEBHOOKS (reversals), ARCHITECTURE (where the gate sits), RUNBOOK section 15 | reviewed |

Verified here (stand-in runner, not pytest): 183 distinct tests pass across non-FastAPI files; chaos 9/9.
One FastAPI-only test is not run (`test_production_refuses_to_start_without_a_partner_adapter`), and
`tests/test_hardening.py` could not be run at all (it imports FastAPI).

## 2. Checked and left unchanged, with reasons

- **Decision gates (`decision.py`).** Already present: authority, confidence, timing, amount ceiling, kill switch, velocity and
  merchant caps. Not duplicated. The 2.9 change adds only the in-flight hold, which the existing gates did not cover.
- **Webhook signature, replay, ordering (`webhooks.py`).** Constant-time comparison, timestamp window, dedup and transition guard
  already present and tested. No new defect found by reading.
- **Outbound partner calls (`adapters/http_psp.py`).** Redirects refused, timeouts set, reply size capped, SSRF guard in place.
  Not changed.
- **Rate limit (`ratelimit.py`).** Counter upsert is atomic per row. Under PostgreSQL, two concurrent requests at the boundary may
  both be admitted; this is an accepted approximation, noted below. Not changed.

## 3. Not done in 2.9, with reasons

- **service.py decomposition.** Still deferred. The in-flight check and its helper belong in `decision.py` or a new `actions.py`.
  Moving them now would be a refactor of the money path without the full gate green. Planned for after section 5.
- **api.py validation, error shape, scope checks on every route.** Needs FastAPI tests.
- **Lease fencing and migration rollback (A10).** Needs PostgreSQL concurrency runs.
- **DNS rebinding for the partner URL.** The application does not resolve hostnames. Egress policy must block private answers.
  Not verifiable here.
- **Audit head publication.** `sign_head` exists, but nothing yet publishes the head on a schedule. Until that job exists the
  protection is not active. This is the most important open item in this stage.

## 4. Risks and open items

1. Nothing since 2.2 has run in CI. The `docker` and `smoke` jobs have never run.
2. A reversal the partner never confirms holds its case until ops act. Alert and runbook exist; the response is manual.
3. Audit head signing is inactive until a scheduled job publishes `sign_head` output outside the database. Owner needed.
4. The in-flight hold relies on the partner's status poll or webhook. If the partner reports FAILED while a reversal is in flight,
   the case stays held. Confirm this is the desired outcome with compliance.
5. Webhook alert thresholds and `PivaanWebhookOutOfOrder` (more than 10 per hour) are guesses.

## 5. Verification commands

```bash
pip install -r requirements-dev.txt
PYTHONPATH=. pytest -q
PYTHONPATH=. python scripts/chaos.py                    # must report 9/9
python scripts/demo.py > /dev/null
docker run --rm -v "$PWD/ops:/ops" --entrypoint promtool prom/prometheus:v2.54.1 check rules /ops/alerts.yml
python /tmp/run_tests.py . tests/test_action_gates.py tests/test_audit_integrity.py   # stand-in only, not pytest
```

Before merging, also run the mutation check for `_reversal_in_flight`: disable the hold, confirm
`tests/test_action_gates.py::test_pending_reversal_is_not_requested_twice` fails, then restore.

## 6. Next stage, in order

1. Run section 5 in a networked environment. Fix CI failures before new feature work.
2. Publish the audit head on a schedule outside the database (`sign_head`), and add a test for the publication job.
3. Move the in-flight check and `_reversal_in_flight` into `decision.py` or `actions.py`, then continue the `service.py` split with chaos green.
4. api.py: one error shape, validation and idempotency keys on mutating routes, scope checks on every route.
5. A10 migration rollback and lease fencing on PostgreSQL 16.
6. Confirm the FastAPI-only tests, including `test_hardening.py`, pass in CI.

## 7. Do not

- Do not re-enable re-requesting of PENDING reversals to make a test pass. Fix the partner mapping or the contract.
- Do not store the audit head secret in the database.
- Do not split `service.py` before the full gate is green.
