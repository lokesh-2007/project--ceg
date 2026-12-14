# Pi Vaani: Engineering Handoff

Version 2.3.0-rc1. The 2.1.0 text below is kept for reference; the status table is current. Read this first. Then read `docs/RUNBOOK.md` for operations and `docs/SAFETY.md` for controls.

## 1. What this system is

A resolution and compliance layer for UPI-style payments that are debited but not credited, or stuck pending.
It tracks each case against the RBI reversal timeline, asks the payment partner to reverse, escalates with a
complaint draft, and keeps a tamper-evident record. **It never holds or moves money.**

## 2. Status at handoff

| Area | State |
|---|---|
| Case lifecycle, reversal windows, decision gates | Complete, tested |
| Payment intents and recovery | Complete, tested |
| Partner resilience (retries, shared breaker) | Complete, tested against simulator |
| Signed webhook intake | Complete, tested; contract in `docs/WEBHOOKS.md` |
| Operator controls (pause, two-person resume, voids, compensation, findings) | Complete, tested |
| Safety (kill switch, caps, invariants, retention, rate limits) | Complete, tested |
| Storage (SQLite dev, PostgreSQL prod, 7 migrations) | Complete; PostgreSQL verified |
| Monitoring (Prometheus metrics, readiness) | Complete |
| **Partner adapter** | **Not started. Blocked on a partner sandbox** |
| **Docker image build, staging deploy** | **Not verified. Docker unavailable where this was built** |
| **Legal and compliance sign-off** | **Not started** |
| **Penetration test** | **Not started** |
| **Dashboard** | Demo quality only. Not a product UI |

Test status: 162 tests and 8 chaos scenarios passing (SQLite and PostgreSQL 16 for the database-dependent tests).

## 3. Repository layout

```
pivaan/            application package
  api.py           HTTP routes, auth dependencies, middleware
  service.py       orchestration: payments, lifecycle, leases, controls, reads
  decision.py      recommender and deterministic gates (policy version 2026-11.1)
  rules.py         states, transitions, reversal windows, limits
  safety.py        kill switch, caps, invariant checks, two-person resume
  resilience.py    retries, shared circuit breaker, PSP gateway
  psp.py           partner adapter contract and SimulatedPSP
  webhooks.py      signature check, replay window, parsing
  reconcile.py     settlement CSV parsing, matching, findings workflow
  migrations.py    versioned schema (1 to 7), SQLite and PostgreSQL
  config.py        environment settings and production checks
  auth.py          hashed API keys and roles
  customer.py      plain-language customer messages
  chaos.py         failure scenarios
tests/             pytest suite (SQLite and PostgreSQL parametrised where relevant)
scripts/           demo.py, chaos.py, create_key.py
docs/              RUNBOOK, SAFETY, WEBHOOKS, PRODUCT, ARCHITECTURE
.github/workflows/ CI: tests, demo, Docker build
```

## 4. Running it

```bash
pip install -r requirements-dev.txt
PYTHONPATH=. pytest -q                 # 162 tests
PYTHONPATH=. python scripts/chaos.py   # 8 scenarios, must all pass
python scripts/demo.py                 # narrated walkthrough
uvicorn pivaan.api:app --reload        # dashboard at http://localhost:8000 (development mode)
```

Production needs `PIVAAN_ENV=production`, PostgreSQL, a 32+ character token secret and webhook secret,
`PIVAAN_CLOCK=system`, and a real partner adapter. The app refuses to start without these.

## 5. Decisions the code makes that someone must own

1. **Retention period (365 days).** Placeholder. Legal decides.
2. **Calendar days, not working days, for reversal windows.** Confirm against current RBI text.
3. **Merchant daily reversal cap (50).** Business decision. Tune on real volume.
4. **Stuck threshold (120 seconds) and breaker settings (3 failures, 30 seconds).** Tune on real traffic.
5. **Payer velocity threshold (more than 5 payments in 10 minutes needs approval).** Tune.
6. **Compensation amount (Rs 100 per day late).** Taken from the RBI circular; verify the current text.
7. **Policy version `2026-11.1`.** Any gate change must bump this and must pass chaos scenarios.

## 6. Known limits (honest list)

- Recommender is rules only. No ML model.
- Customer messages are English only.
- Dashboard is a single page for demos, with no accessibility review.
- Rate limits use fixed one-minute windows, so bursts at window edges can briefly exceed the nominal limit.
- Voided intents are not reversed if the partner later confirms them. The webhook path records such events as unknown references for review.
- Stale intents can only be resolved by a person who checks the partner directly.
- Compensation is calculated and tracked, but Pi Vaani does not pay it. The bank must.
- The simulator reports every payment as successful unless configured otherwise. It is blocked in production by config checks.

## 7. Next steps, in order

1. **Partner sandbox and adapter.** Map the partner's callbacks onto `docs/WEBHOOKS.md` and its API onto `psp.py`. Add contract tests that run the same scenarios as the chaos suite against the real sandbox.
2. **Legal review.** Confirm the instruction-only model, retention, working-day rules, and the customer messages.
3. **Docker and staging.** Build the image in CI, deploy to staging with PostgreSQL, run the chaos suite there, and scrape metrics.
4. **Penetration test** of auth, tenant isolation, webhook verification, and rate limiting.
5. **Real UI.** Replace the demo dashboard with a proper ops console and a merchant view. Include accessibility review.
6. **Tune thresholds** on staging, then production, and record the values in `docs/RUNBOOK.md`.

## 8. Who to ask

Engineering owns the code and the runbook. Compliance owns retention, working-day rules, and customer wording.
Partner integration owns the adapter once the partner is named.

## 9. Acknowledgements

Ideas were studied from public projects covering ledgers, sagas, payment chaos testing, reconciliation, retry
design, and Postgres work queues. The code is original. Ledger-py and payment-engine have no license file, so
only ideas were used from them. See `docs/ARCHITECTURE.md`.
