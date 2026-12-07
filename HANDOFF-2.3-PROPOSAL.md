# Pi Vaani: 2.3 Proposal (for approval, not started)

Baseline: `pivaan-v2-2.2-wip.zip`. Read `HANDOFF-2.2.md` first. This is a proposal. No 2.3 code has been written.

## 1. Why 2.3 cannot start with new features yet

2.2 has not passed its own gate. Its acceptance criteria (HANDOFF-NEXT.md section 5) require the full pytest
suite, PostgreSQL 16 runs, the Docker smoke test and the runbook dry run. None has run, because the build
environment had no network access. Starting new features on an unverified base multiplies the risk.

## 2. Proposed 2.3 scope

### Part 1: close 2.2 (must be first, no scope change)
- Run the full suite on SQLite and PostgreSQL 16 in CI. Fix failures.
- Add the end-to-end test: `create_app` with `PIVAAN_PARTNER_URL` pointing at the stub, full payment flow.
- A3: Docker build and compose smoke test in CI.
- A10: migration 7 rollback notes and a tested downgrade path.

### Part 2: carry-over items from the 2.2 plan, if time allows
- A7 thresholds moved to documented config, with defaults and rationale.
- A8 daily stale-intent export for ops.
- A6 Prometheus alert rules matching RUNBOOK section 10.

### Part 3: needs a decision before it is scoped (do not start without sign-off)
- A4 ops console v1, frozen to the RUNBOOK procedures. Build as a separate frontend project, as recommended.
- A5 merchant view. Depends on the customer-message wording review (B5).
- Sandbox adapter run against the real partner. Depends on B1.
- Localisation beyond English. Depends on B5.

## 3. Explicitly not in 2.3
- Money movement, a funds path, or a second partner.
- An ML recommender.
- Any change to the decision policy without a `POLICY_VERSION` bump and a chaos re-run.

## 4. Exit criteria
- Part 1 passes in CI. This is non-negotiable before any Part 2 or 3 work merges.
- Every behaviour change touching money paths has a test that fails on the previous version.
- `HANDOFF.md`, `CHANGELOG.md` and `RUNBOOK.md` updated for the release.

## 5. Decisions needed from you
1. Approve Part 1 as the first step.
2. Choose which Part 2 items go in 2.3 (I recommend A6 and A7, as they are smallest).
3. Confirm the Part 3 items are deferred to 2.4 unless the owners of B1, B5 and the ops team confirm dates.

## 6. Progress log

- Step 1 (2.2 gate): still blocked. Package index unreachable from the build sandbox; FastAPI and pytest not installed.
- A6 alert rules: written as `ops/alerts.yml` (7 rules). Parsed and checked against exported metric names. Not run through `promtool`, which is not installed here.
  - Added two rules for the 2.2 `conflict` and `out_of_order` webhook results, which the runbook did not cover.
  - Known gap: `pivaan_compensation_owed_paise` and `pivaan_findings_open` are computed by `metrics()` but not exported on `/api/metrics`. Exporting them changes the API and needs a FastAPI test, so it is left for step 1.
  - `pivaan_webhooks_total` is a count taken from the database. `increase()` is correct only while those rows are never deleted. Confirm retention (B3) does not prune `webhook_events`.
