# Pi Vaani: Handoff for the Next Stage (after partial 2.2.0)

Read `HANDOFF.md` (2.1.0 system) first. This file records what 2.2.0 work exists now, what was verified
and how, and what the next stage must do. Nothing here has been released.

## 1. Status

| Item | State |
|---|---|
| A9 sliding-window rate limit | Done in code, 8 new tests pass on SQLite. Old implementation fails the new tests. |
| Webhook ordering guard (money path) | Done in code, 18 tests pass on SQLite. Old implementation fails the behaviour tests. Chaos 8/8 pass. |
| A1 contract tests | Not started. `tests/contract/` does not exist yet. |
| A2 stub partner server | Not started. The HTTP adapter exists, but no local stub server or test for it yet. |
| HTTP partner adapter | Written, partially checked (callback translation only). Not wired into `config.py` or the service. No adapter tests yet. |
| A3 Docker in CI, compose smoke | Not started. Docker not available in the build sandbox. |
| A4 to A8, A10 | Not started. |
| Track B (partner, legal, retention, penetration test, staging) | Outside the code. Owners must confirm dates in writing. |

Version string is still `2.1.0`. Bump to 2.2.0 only when all acceptance criteria in `HANDOFF-NEXT.md` hold.
`POLICY_VERSION` is unchanged (`2026-11.1`): no decision gate changed. The webhook guard changes how partner
events are stored, not the decision policy, but it is a money-path change and needs review.

## 2. Verification, and what it does not cover

This sandbox has no network and no pip, so `pytest` and `fastapi` could not be installed. A small stand-in
runner (`/tmp/run_tests.py`, not part of the repo) executed the tests that do not import FastAPI.

Verified here:
- 125 tests pass across the non-API files, the new rate-limit tests, and the new ordering tests, on SQLite.
  PostgreSQL-parametrised variants were not run (no pgserver).
- Chaos suite: 8/8 pass (`scripts/chaos.py`).
- The two new test files were run against the 2.1.0 code and fail there, so they do detect the old behaviour.

Not verified here, must be run in CI before merge:
- `PYTHONPATH=. pytest -q` in full, including all FastAPI tests (`test_api.py`, `test_webhooks.py`,
  `test_hardening.py`, `test_auth.py`, and `test_config.py::test_production_refuses_to_start_without_a_partner_adapter`).
- PostgreSQL 16 runs of the rate-limit and ordering tests (`database_url` is parametrised).
- `tests/test_hardening.py::test_rate_limit_is_per_key_and_recovers_after_the_window` was edited to match the
  sliding window. Confirm the 429 at 61 seconds and 200 at 121 seconds behaviour in CI.
- `python scripts/demo.py` (CI step).
- Docker build and compose smoke test (A3).

## 3. Changes in this stage

- `pivaan/ratelimit.py`: sliding-window counter. Rejected requests are not counted. Storage unchanged.
- `pivaan/webhooks.py`: `classify_transition()` returns `apply`, `out_of_order` or `conflict`.
- `pivaan/service.py`: `apply_partner_event` uses the classifier. Non-apply verdicts are stored in
  `webhook_events.result`, audited (`webhook.<verdict>`), and returned with `applied: false` and a `reason`.
  The HTTP response is still 200, so partners do not retry set-aside events indefinitely.
- `pivaan/adapters/http_psp.py`, `pivaan/adapters/__init__.py`: reference HTTP adapter and callback translator.
- Tests: `tests/test_ratelimit.py` (new), `tests/test_webhook_ordering.py` (new), `tests/test_hardening.py` (one
  expectation updated).
- `CHANGELOG.md`: 2.2.0 in-progress entry.

## 4. Decisions for the next lead

1. **Webhook verdicts are a business rule.** Treating `FAILED` after `SUCCESS` as a conflict to be reviewed,
   rather than an update, is a choice. Confirm with the partner that terminal statuses are final. If the partner
   can legitimately reverse a success, the table in `classify_transition` must change and chaos must be re-run.
2. **Set-aside events return 200.** Compliance should confirm this is acceptable versus a 409 that makes the
   partner retry. The current choice avoids retry storms, but it means a human must review `webhook_events`
   rows with result `conflict` or `out_of_order`. Add that to the runbook and the findings workflow.
3. **Sliding window is an estimate.** It assumes requests in the previous window were spread evenly. Acceptable
   for abuse protection; not a billing-grade counter.
4. **Adapter wire format is ours, not a partner's.** Replace paths, headers, body shapes and `DEFAULT_STATUS_MAP`
   when the partner is named. Do not change `psp.py`'s contract to fit a partner.

## 5. Next stage, in order

1. Install dependencies in an environment with network. Run the full test suite on SQLite and PostgreSQL 16.
   Fix anything the stand-in runner could not reach. Do not merge until green.
2. Wire the adapter: add `partner_url`, `partner_api_key`, `partner_timeout_seconds` to `Settings` and
   `load_settings`, with validation (https required in production). Only then should `build_adapter` be called
   from `create_app`. Add config tests.
3. A2: write `pivaan/adapters/stub_partner.py`, a local HTTP server implementing the reference wire format,
   with switches for timeout, duplicate responses, 5xx, non-JSON replies, and out-of-order callbacks. Test the
   adapter against it.
4. A1: `tests/contract/` runs the same contract cases against `SimulatedPSP`, the stub, and (later) the
   sandbox: create idempotency, status mapping, reversal idempotency, transient vs permanent classification.
5. Add chaos scenarios for stub timeouts and out-of-order callbacks (acceptance criterion 2).
6. A3: Docker build and compose smoke test in CI against PostgreSQL.
7. Then A7, A8, A10, A4, A5, A6, in the order of `HANDOFF-NEXT.md` section 6.
8. Track B items (B1 to B7) are blocking for pilot and staging. Owners must reply with dates. If B1 is not
   done by phase 4, ship 2.2.0 without the sandbox adapter, as the original plan says.

## 6. Do not

- Do not move money, add a funds path, or add a second partner in this stage.
- Do not change a threshold or gate without bumping `POLICY_VERSION` and re-running chaos.
- Do not weaken the webhook guard to make a partner test pass. Fix the mapping or the contract instead.
- Do not treat the stand-in runner as evidence. It is not pytest.

## 7. Sign-off

| Role | Name | Date |
|---|---|---|
| Incoming engineering lead | | |
| Compliance owner | | |
| Business owner (partner) | | |
