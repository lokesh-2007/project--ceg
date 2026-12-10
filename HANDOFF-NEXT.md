# Pi Vaani: Handoff for Version 2.2.0

Prepared against baseline 2.1.0. Read `HANDOFF.md` first for the current system. This file covers what the
next version must deliver, how to know it is done, and what must be decided before work starts.

## 1. Starting point

- Baseline: 2.1.0. 162 tests and 8 chaos scenarios pass on SQLite and PostgreSQL 16.
- Partner adapter: not started. Everything runs against `SimulatedPSP`.
- Docker image and staging: not verified.
- Legal review, penetration test: not started.

Confirm the baseline before branching:

```bash
PYTHONPATH=. pytest -q && PYTHONPATH=. python scripts/chaos.py
```

## 2. Goal of 2.2.0

Move Pi Vaani from "correct against a simulator" to "ready for a partner sandbox and a staging environment".
Two tracks run in parallel. Track A is engineering with no external dependencies. Track B needs people outside
the codebase.

## 3. Scope

### Track A: engineering (start now)

| ID | Item | Why | Touches |
|---|---|---|---|
| A1 | Partner adapter **interface contract tests**: a test suite any adapter must pass (create idempotency, status mapping, reversal idempotency, transient vs permanent errors) | Lets the sandbox adapter be checked the moment it exists | `psp.py`, new `tests/contract/` |
| A2 | Adapter scaffold with a **fake HTTP partner** (local stub server) that behaves like the real contract: timeouts, duplicates, out-of-order callbacks | Tests the adapter without a sandbox | new `pivaan/adapters/`, `tests/` |
| A3 | Docker image build verified in CI; `docker compose up` smoke test in CI against PostgreSQL | Closes the 2.1 gap | `Dockerfile`, `.github/workflows/ci.yml` |
| A4 | Ops console v1: case list with cursor paging, case detail with timeline and gates, pause/resume, voids, compensation, findings | Replaces the demo dashboard | `pivaan/static/`, or a separate frontend |
| A5 | Merchant view: own cases only, customer-message wording, no internal states | Merchants need status without internals | `api.py`, `static/` |
| A6 | Metrics alerts as code (Prometheus rules) matching `docs/RUNBOOK.md` section 10 | Makes monitoring operational | new `ops/alerts.yml` |
| A7 | Threshold config review: move stuck, breaker, cap, velocity values to documented config with defaults and rationale | Makes tuning possible without code changes | `config.py`, `docs/RUNBOOK.md` |
| A8 | Stale intent auto-report: daily export of unconfirmed intents for ops | Reduces manual hunting | `service.py`, `api.py` |
| A9 | Fix known limit: fixed-window rate limit edge bursts. Move to sliding window or token bucket | Known weakness | `ratelimit.py` |
| A10 | Migration rollback notes and a tested downgrade path for migration 7 | Deploy safety | `migrations.py`, `docs/` |

### Track B: outside the codebase (must start now, they take weeks)

| ID | Item | Owner | Blocks |
|---|---|---|---|
| B1 | Partner named and sandbox credentials obtained | Business | A-adapter work, staging |
| B2 | Legal opinion on the instruction-only model and whether any payment authorisation applies | Counsel | Pilot |
| B3 | Retention period decision (365 days is a placeholder) | Compliance | Production |
| B4 | Working-day vs calendar-day reversal windows, from current RBI text | Compliance | Deadline logic change, if needed |
| B5 | Customer messages reviewed for Hindi and Tamil by native speakers | Product | Localised release |
| B6 | Penetration test scheduled | Security | Pilot |
| B7 | Staging infrastructure (PostgreSQL, container host, secrets store) | Platform | A3, pilot |

## 4. Out of scope for 2.2.0

- Real money movement. Pi Vaani does not hold or move funds, and this does not change in 2.2.
- ML recommender. Rules stay until there is enough labelled data from pilot.
- Multi-partner routing. One partner adapter first.
- Localisation beyond English until B5 completes.

## 5. Acceptance criteria

2.2.0 is done when all of these hold:

1. All 2.1 tests pass, plus the contract suite from A1, which passes against the simulator and the stub partner.
2. The chaos suite passes unchanged, and new scenarios for the stub partner's timeouts and out-of-order callbacks are added and pass.
3. `docker compose up` brings the stack to a healthy state in CI, and the smoke test passes against PostgreSQL.
4. The ops console can complete every operator procedure in `docs/RUNBOOK.md` without the API directly. Verify each procedure by hand once.
5. Prometheus alert rules fire correctly against a stub in a test (A6).
6. No change to the decision policy without bumping `POLICY_VERSION` and re-running chaos. Current version: `2026-11.1`.
7. `HANDOFF.md` is updated to 2.2.0. `CHANGELOG.md` has an entry.
8. Any behaviour change that touches money paths has a test that fails on the previous version.

## 6. Work plan

| Phase | Weeks (indicative) | Work |
|---|---|---|
| 1 | 1 | Confirm baseline. Start Track B. A3 (Docker in CI). A9 (rate limit). |
| 2 | 2 to 3 | A1 contract tests. A2 stub partner. A7 thresholds. A8 intent report. |
| 3 | 3 to 5 | A4 ops console. A5 merchant view. A6 alert rules. A10 migration rollback. |
| 4 | 5 to 6 | Integrate the sandbox adapter if B1 is complete. Run contract suite against sandbox. Staging deploy (B7). |
| 5 | 6 to 7 | Verification, runbook dry run, penetration test fixes, release. |

If B1 is not complete by phase 4, ship 2.2.0 without the sandbox adapter. Keep the stub adapter as the
reference for the contract. Do not skip contract tests to hit a date.

## 7. Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| Partner sandbox behaves differently from the documented contract | High | The contract suite flags differences. Record them as partner-specific mappings, not as changes to the core contract. |
| Legal opinion requires a different business model | Medium | Keep the instruction-only boundary in code. Do not build money movement to satisfy a timeline. |
| Ops console scope grows | High | Freeze the list in A4 to the RUNBOOK procedures. Anything else goes to 2.3. |
| Threshold changes alter outcomes without anyone noticing | Medium | Every threshold change goes through the chaos suite and a dated entry in the runbook. |
| Docker works locally but not in CI | Medium | A3 is first in phase 1 so problems surface early. |

## 8. Decisions needed before phase 2

1. Which partner, and which sandbox tier (sandbox access can take weeks).
2. Ops console: build in this repo as static files, or as a separate frontend project. Recommendation: separate
   project, reading the same API, so the API stays the single source of rules.
3. Hosting target for staging (cloud provider and managed PostgreSQL).
4. Owner for threshold tuning after staging.

## 9. Definition of handoff complete

- This file is reviewed by the next lead, who records their name and date below.
- Track B owners have confirmed their dates in writing.
- Phase 1 is started, and its first pull request is open.

| Role | Name | Date |
|---|---|---|
| Incoming engineering lead | | |
| Compliance owner | | |
| Business owner (partner) | | |

## 10. Progress log

| ID | Status at 2.2.0-alpha | Notes |
|---|---|---|
| A1 | Done | `tests/contract/`. Runs against SimulatedPSP and StubPartnerAdapter. A real adapter adds one line. |
| A2 | Done (stub) | `pivaan/adapters/stub_partner.py`, scripted faults, fault tests in `tests/test_partner_faults.py`. |
| A3 | Written, **not verified** | Docker build and compose smoke job in CI. First CI run must be checked by a person. |
| A4 | Not started | Ops console. Separate project per the recommendation in section 8. |
| A5 | Not started | Merchant view. Depends on A4 decision. |
| A6 | Not started | Prometheus alert rules. Next in phase 3. |
| A7 | Done | `pivaan/thresholds.py` and generated `docs/THRESHOLDS.md`. Owners need confirming. |
| A8 | Done | `GET /api/reports/stale-intents.csv`. Scheduling the export is an ops task. |
| A9 | Done | Sliding-window limiter. Full recovery takes two windows, documented. |
| A10 | Not started | Migration 7 downgrade notes. Phase 3. |
| B1 to B7 | Owners not confirmed in this repo | Track in the business plan, not in code. |

Test status at this point: 184 tests and 8 chaos scenarios pass locally.
