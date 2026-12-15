# Pi Vaani v2

A resolution and compliance layer for stuck UPI-style payments. When a customer
is debited but the merchant or payee is not credited, Pi Vaani tracks the case
against the RBI reversal deadline, drives the payment partner through a narrow
adapter, drafts the complaint if the deadline passes, and keeps an audit trail
that can be verified.

**Pi Vaani never holds or moves money.**

## Quick start

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt

# Tests (19 checks: rules, flows, integrity, API)
PYTHONPATH=. pytest -q

# Scripted demo in the terminal
python scripts/demo.py

# Dashboard and API
uvicorn pivaan.api:app --reload --port 8000
# open http://localhost:8000
```

## Configuration

| Variable | Default (development) | Notes |
|---|---|---|
| `PIVAAN_ENV` | `development` | `production` enables strict startup checks |
| `PIVAAN_DATABASE_URL` | `pivaan.db` (SQLite) | `postgresql://...` in production |
| `PIVAAN_SIMULATOR` | `1` (`0` in production) | Enables simulator routes |
| `PIVAAN_TOKEN_SECRET` | dev value | Required, 32+ characters, in production |
| `PIVAAN_SWEEP_SECONDS` | `30` | `0` disables the background sweeper |
| `PIVAAN_STUCK_AFTER_SECONDS` | `120` | Pending time before a case is marked STUCK |
| `PIVAAN_LOG_LEVEL` | `INFO` | Logs are JSON, one object per line |

Production refuses to start if the simulator is on, the secret is the development value
or too short, or the database is not PostgreSQL.

Schema changes are versioned migrations in `pivaan/migrations.py`. They apply
automatically at startup and are recorded in `schema_migrations`.

## What it does

- **Detects** payments that hang past two minutes (`STUCK`).
- **Tracks** the reversal clock: T+1 for P2P, T+5 for merchant payments, per RBI circular RBI/2019-20/67.
- **Blocks retaps** of the same payer, merchant, and amount within two minutes.
- **Decides** with explicit gates (authority, confidence, timing, amount, payer velocity). Risk spikes need human approval.
- **Reverses** through the partner, with idempotent keys and retries.
- **Escalates** overdue cases with a complaint draft that cites the circular and accrued compensation.
- **Audits** every transition, decision, and failed action in a hash chain that can be verified.

## Security model

- Every request except `/api/health` and the dashboard needs an `X-API-Key` header.
- Keys are created with `python scripts/create_key.py` and stored only as hashes.
- **merchant** keys create payments for their own merchant and see only their own cases.
  The merchant is taken from the key, never from the request body.
- **ops** keys see all cases and can approve flagged actions, run sweeps, verify the audit chain,
  and use the simulator.
- Other tenants' cases return `404`, not `403`, so IDs cannot be probed.
- Simulator routes exist only when `PIVAAN_SIMULATOR=1`. Production sets it to `0`.

## Deploy

**Important:** the production image will exit at startup until a real partner adapter is
implemented and configured. This is intentional. The simulator must never run in production.
Use `docker compose` for staging with `PIVAAN_ENV=development` and the simulator enabled.

```bash
export PIVAAN_TOKEN_SECRET="$(python -c 'import secrets;print(secrets.token_urlsafe(32))')"
export POSTGRES_PASSWORD="$(python -c 'import secrets;print(secrets.token_urlsafe(16))')"
docker compose up --build -d
docker compose exec pivaan python scripts/create_key.py --role ops --name "ops-lead"
```

Run one replica. The sweeper runs in-process, so two replicas would both sweep.
Distributed sweeping (leases or a job queue) is on the roadmap.

## Safety controls

Read `docs/SAFETY.md` for every control, where it lives, and how it is tested.
Operators use these endpoints (ops keys only):

- `POST /api/controls/automation` with `{"paused": true}` pauses all automatic reversals and escalations.
- `GET /api/invariants` lists any state-integrity violations.
- `PIVAAN_MERCHANT_DAILY_REVERSAL_CAP` (default 50) caps automatic reversals per merchant per day.

## Deploying

Staging is ready to deploy: see `docs/DEPLOYMENT.md`. Production is blocked by the gates listed there.

## Consoles

- Operations: `http://<host>/ops` (ops key). Procedures are in `docs/RUNBOOK.md`.
- Merchant: `http://<host>/merchant` (merchant key). Shows only customer-facing status.
- Alerts: `ops/alerts.yml`. Preflight before deploy: `scripts/preflight.py`.
- Migrations and recovery: `docs/MIGRATIONS.md`.

## Partner integration surface

- Signed webhook intake (`POST /api/webhooks/partner`): see `docs/WEBHOOKS.md`.
- Metrics for Prometheus (`GET /api/metrics`, ops keys): cases by state, open cases, unconfirmed intents,
  webhook results, automation status, invariant violations, and partner circuit state.
- Failure scenarios: `python scripts/chaos.py` runs eight scenarios against the real service
  (flaky partner, duplicate and forged webhooks, outage and recovery, retap storm, kill switch, crash recovery).

Operating procedures (pause, two-person resume, stale intents, circuit, invariants, reconciliation): `docs/RUNBOOK.md`.

## Reconciliation

Ops uploads a partner settlement file (CSV: `psp_ref, amount_paise, status, settled_on`)
to `POST /api/reconciliation/runs`. The report lists matches and mismatches: amount
differences, partner-credited cases still open, partner-failed cases that succeeded,
unknown references, and successes missing from the file. Reconciliation never moves money.
Every run is stored and audited.

The product roadmap and the work still needed before real customers are in `docs/PRODUCT.md`.

## API

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/payments` | Create a payment (idempotency key required) |
| GET | `/api/cases` | List cases |
| GET | `/api/cases/{id}` | Case detail: timeline, decisions, actions, complaint |
| POST | `/api/cases/{id}/tick` | Advance one case |
| POST | `/api/cases/{id}/approve` | Record ops approval for a flagged reversal |
| POST | `/api/sweep` | Advance every open case |
| GET | `/api/audit/verify` | Verify the audit chain |
| POST | `/api/sim/payments/{id}/resolve` | Simulator: set partner status |
| POST | `/api/sim/payments/{id}/reversal-mode` | Simulator: `ok`, `fail`, or `never` |
| POST | `/api/clock/advance` | Simulator: fast-forward the clock |

`sim_*` fields on `POST /api/payments` only exist for the simulator.

## Layout

```
pivaan/        core package (rules, decision, service, psp, audit, api, static UI)
tests/         pytest suite
scripts/demo.py  narrated scripted demo
docs/ARCHITECTURE.md  design, lifecycle, gates, production path, limits
```

## Status

Working prototype with the core flows, gates, audit, and dashboard. Not yet built:
ML recommender, settlement reconciliation, decline-location taxonomy, chaos scenario
runner, real partner adapters, authentication. See `docs/ARCHITECTURE.md` under "Known limits".

## Credits

Architecture ideas were studied from public projects (see the Acknowledgements
section of `docs/ARCHITECTURE.md`). All code in this repository was written for it.
This is not legal advice. Verify regulatory figures against the current RBI text.
