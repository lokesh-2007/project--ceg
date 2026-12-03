# Pi Vaani: Engineering Handoff

Version 2.2.0. Read this first. Then read `docs/RUNBOOK.md` for operations (section 13 covers tunable thresholds)
and `docs/SAFETY.md` for controls. The plan for this release is in `HANDOFF-NEXT.md`; this file records what
was delivered against it.

## 1. What this system is

A resolution and compliance layer for UPI-style payments that are debited but not credited, or stuck pending.
It tracks each case against the RBI reversal timeline, asks the payment partner to reverse, escalates with a
complaint draft, and keeps a tamper-evident record. **It never holds or moves money.**

## 2. Status at handoff

| Area | State |
|---|---|
| Case lifecycle, reversal windows, decision gates | Complete. Policy unchanged (`POLICY_VERSION` 2026-11.1) |
| Payment intents and recovery | Complete, tested |
| Partner resilience (retries, shared breaker) | Complete, tested against simulator and HTTP stub |
| Partner adapter contract | **New in 2.2.0.** Seven-check suite in `tests/contract/`. Passes on simulator and HTTP stub |
| HTTP partner adapter | **New in 2.2.0.** Stdlib client in `pivaan/adapters/`. Tested against the local stub only |
| Partner sandbox adapter | **Not started. Blocked on a partner and sandbox credentials (B1)** |
| Signed webhook intake | Complete, tested; contract in `docs/WEBHOOKS.md` |
| Operator controls (pause, two-person resume, voids, compensation, findings) | Complete, tested |
| Safety (kill switch, caps, invariants, retention) | Complete, tested |
| Rate limiting | **Changed in 2.2.0:** sliding window, no longer fixed |
| Thresholds | **Changed in 2.2.0:** retap, velocity and risk window now configurable. Defaults unchanged |
| Stale-intent export | **New in 2.2.0:** script and CSV endpoint |
| Storage (SQLite dev, PostgreSQL prod, 7 migrations) | Complete. No new migration in 2.2.0 |
| Monitoring (Prometheus metrics, readiness) | Complete. Alert rules as code **not started (A6)** |
| Docker image, compose stack, CI smoke job | **Written, not run.** Docker was not available where this was built (see section 6) |
| Ops console, merchant view | **Not started (A4, A5).** Dashboard is still demo quality |
| Migration 7 rollback | **Not started (A10)** |
| Legal and compliance sign-off | Not started (Track B) |
| Penetration test | Not started (Track B) |

## 3. Test status

Run on the 2.2.0 tree in an environment **without FastAPI and without PostgreSQL**:

- `PYTHONPATH=. python scripts/chaos.py`: **10 of 10 scenarios pass** (was 8).
- `pytest` excluding the three FastAPI modules: **61 pass, 108 skip, 2 fail.** Both failures are
  `ModuleNotFoundError: fastapi`, not logic failures. The skips are the PostgreSQL variants (no `pgserver`).

**Not verified by running:** `tests/test_api.py`, `tests/test_hardening.py`, `tests/test_webhooks.py`, and all
PostgreSQL-parametrised tests. These need `requirements-dev.txt` and PostgreSQL 16. Two of the changes below
touch those modules and have not been executed:

- `tests/test_hardening.py`: the reset assertion now waits 121 s instead of 61 s, for the sliding window.
- `pivaan/api.py`: passes the new thresholds into `PivaanService`, and adds `GET /api/intents/stale.csv`.

Run the full suite before relying on this release:

```bash
pip install -r requirements-dev.txt
PYTHONPATH=. pytest -q                 # all modules, SQLite and PostgreSQL
PYTHONPATH=. python scripts/chaos.py   # 10 scenarios, must all pass
```

## 4. Repository layout

```
pivaan/            application package
  api.py           HTTP routes, auth dependencies, middleware
  service.py       orchestration: payments, lifecycle, leases, controls, reads
  decision.py      recommender and deterministic gates (policy version 2026-11.1)
  rules.py         states, transitions, reversal windows, policy constants
  safety.py        kill switch, caps, invariant checks, two-person resume
  resilience.py    retries, shared circuit breaker, PSP gateway
  psp.py           partner adapter protocol, error classes, SimulatedPSP
  adapters/        http_partner.py (HTTP client adapter), stub_partner.py (local partner stub)
  webhooks.py      signature check, replay window, parsing
  reconcile.py     settlement CSV parsing, matching, findings workflow
  reports.py       stale-intent report (read-only)
  ratelimit.py     sliding-window rate limit, counters in the database
  migrations.py    versioned schema (1 to 7), SQLite and PostgreSQL
  config.py        environment settings and production checks
  auth.py          hashed API keys and roles
  customer.py      plain-language customer messages
  chaos.py         failure scenarios (10)
tests/             pytest suite
  contract/        partner adapter contract, run per adapter
  adapters/        HTTP adapter behaviour against the stub
scripts/           demo.py, chaos.py, create_key.py, stale_intents_report.py, smoke.sh
docs/              RUNBOOK (incl. sections 12 and 13), SAFETY, WEBHOOKS, PRODUCT, ARCHITECTURE
.github/workflows/ CI: tests, chaos, demo, Docker build, compose smoke test
```

## 5. Running it

```bash
pip install -r requirements-dev.txt
PYTHONPATH=. pytest -q                 # full suite
PYTHONPATH=. python scripts/chaos.py   # 10 scenarios, must all pass
python scripts/demo.py                 # narrated walkthrough
python scripts/stale_intents_report.py --out stale.csv   # daily ops export
uvicorn pivaan.api:app --reload        # dashboard at http://localhost:8000 (development mode)

docker compose up -d --wait            # production-like stack; needs POSTGRES_PASSWORD,
./scripts/smoke.sh                     # PIVAAN_TOKEN_SECRET and PIVAAN_WEBHOOK_SECRET set
```

Production needs `PIVAAN_ENV=production`, PostgreSQL, a 32+ character token secret and webhook secret,
`PIVAAN_CLOCK=system`, and a real partner adapter. The app refuses to start without these.

## 6. What was not verified, and why

- **Docker build and compose stack.** Docker is not available in the build environment. The compose file
  and CI job are written, but the job has never run. Expect small fixes on first run.
- **Compose production fix.** `docker-compose.yml` did not set `PIVAAN_WEBHOOK_SECRET`, so production would
  have refused to start. That is fixed. The production config check was run with the compose environment
  and passes.
- **FastAPI and PostgreSQL tests.** See section 3.

## 7. Decisions the code makes that someone must own

1. **Retention period (365 days).** Placeholder. Legal decides.
2. **Calendar days, not working days, for reversal windows.** Confirm against current RBI text. Not configurable.
3. **Merchant daily reversal cap (50).** Business decision. Tune on real volume. Configurable.
4. **Stuck threshold (120 s), breaker (3 failures, 30 s), retap (120 s), payer velocity (5 per 600 s).**
   Tune on real traffic. All configurable with defaults equal to the tested values. Record every change in the
   threshold change log in `docs/RUNBOOK.md` section 13. That log is empty. Owner not yet named.
5. **Compensation amount (Rs 100 per day late).** Taken from the RBI circular; verify the current text.
6. **Policy version `2026-11.1`.** Unchanged in 2.2.0. The gate logic is the same, only the velocity limit is
   now a parameter with the same default. Any change to gate logic must bump this and pass chaos.

## 8. Known limits (honest list)

- Recommender is rules only. No ML model.
- Customer messages are English only.
- Dashboard is a single page for demos, with no accessibility review.
- Rate limit is a sliding-window *estimate*. It assumes requests in the previous window were evenly spread. It
  cannot be exceeded by a boundary burst, but a limit can briefly be reached a few requests early or late.
- Voided intents are not reversed if the partner later confirms them. The webhook path records such events
  as unknown references for review.
- Stale intents can only be resolved by a person who checks the partner directly.
- Compensation is calculated and tracked, but Pi Vaani does not pay it. The bank must.
- The simulator reports every payment as successful unless configured otherwise. It is blocked in production
  by config checks.
- **Adapter contract includes simulation arguments.** `create_payment` takes `outcome` and `reversal_mode`,
  which only the simulator and stub use. A production adapter must ignore them. Removing them from the
  protocol is a reasonable cleanup once the sandbox adapter exists.
- **Webhook status is not monotonic.** `apply_partner_event` stores whatever status arrives last. Case decisions
  re-read the partner's status before acting, which is why the out-of-order chaos scenario passes. The sandbox
  adapter should keep that behaviour, and the contract suite should be extended to cover webhook ordering once
  the partner's webhook contract is known.
- The HTTP adapter's endpoint paths and field names are our own design, not the partner's. Map them to the
  real API when the sandbox arrives.

## 9. Next steps, in order

Phases 1 and 2 of `HANDOFF-NEXT.md` are done in code. Phase 3 onward is open.

1. **Run the full suite and the Docker job in CI.** Fix whatever the first run shows (section 6).
2. **Phase 3 (A4, A5, A6, A10).** Ops console built to the RUNBOOK procedures. Merchant view. Prometheus alert
   rules, tested against a stub. Migration 7 downgrade path. Freeze the ops console scope to RUNBOOK procedures.
3. **Phase 4 (sandbox).** Once B1 is complete: write the sandbox adapter, run the contract suite against it, record
   partner-specific mappings separately from the core contract. If B1 is late, ship 2.2.0 without it. Keep the
   stub as the reference.
4. **Track B, running in parallel.** Partner (B1), legal opinion (B2), retention (B3), working-day rules (B4),
   Hindi and Tamil review (B5), penetration test (B6), staging infrastructure (B7).
5. **Phase 5.** Runbook dry run: every procedure in `docs/RUNBOOK.md` performed by hand once through the ops console.
   Penetration-test fixes. Release.

## 10. Who to ask

Engineering owns the code and the runbook. Compliance owns retention, working-day rules, and customer wording.
Partner integration owns the adapter once the partner is named.

## 11. Definition of handoff complete

- This file is reviewed by the next lead, who records their name and date below.
- Track B owners have confirmed their dates in writing.
- Phase 3 is started, and its first pull request is open.

| Role | Name | Date |
|---|---|---|
| Incoming engineering lead | | |
| Compliance owner | | |
| Business owner (partner) | | |

## 12. Acknowledgements

Ideas were studied from public projects covering ledgers, sagas, payment chaos testing, reconciliation, retry
design, and Postgres work queues. The code is original. Ledger-py and payment-engine have no license file, so
only ideas were used from them. See `docs/ARCHITECTURE.md`.
