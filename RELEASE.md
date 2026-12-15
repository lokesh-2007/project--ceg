# Pi Vaani 2.4.2-rc1: Release Record

## Classification

**Release candidate for staging. Not approved for production.**

This build is complete in software terms for staging. It is not production-ready. Production requires the
twelve gates in `docs/DEPLOYMENT.md`, and the application refuses to start in production without a partner adapter.

## What was verified for this release

| Check | Result | How |
|---|---|---|
| Unit, integration, and API tests | 199 passed | `PYTHONPATH=. pytest -q` (SQLite and PostgreSQL 16) |
| Failure scenarios | 8 of 8 passed | `python scripts/chaos.py` |
| Partner adapter contract | Passes for simulator and stub | `tests/contract/` |
| Staging start on PostgreSQL | Started, migrations applied | Live run |
| Post-deploy smoke test | 11 of 11 passed | `scripts/smoke.py` against staging |
| Backup and verified restore | Restored to scratch; audit chain intact | `scripts/backup_db.py` |
| Production refusal without partner | Refused at startup, with reason | Live run |
| Consoles in a DOM against live server | 15 of 15 passed | `scripts/ui_check.py` (jsdom, not a real browser) |
| Preflight for production | Fails, as required | `scripts/preflight.py` |
| JavaScript syntax | Passed | `node --check` |
| Performance (in-memory SQLite, 80k payments) | Measured | `scripts/bench.py`, see `docs/PERFORMANCE.md` |

## What was not verified

- The Docker image build. No container runtime was available. The CI job is written but has never run.
- The consoles in a real browser, with the content security policy applied and layout checked.
- Any real payment partner. No sandbox was available, so no partner behaviour has been tested.
- Load and capacity. No load test has been run.
- Security: no penetration test, no dependency vulnerability scan on the lock file.
- Legal and regulatory: no legal opinion, retention decision, or reversal-window confirmation.

## Known limitations

- The sweeper runs inside each application process. Run one replica until staging soak shows replicas behave well.
- Customer messages are English only.
- Rate limiting uses a sliding-window approximation; full recovery takes two windows.
- Compensation is tracked, never paid, by this system.
- Voided intents are not reversed if the partner later confirms them; such events are recorded for review.

## Artifacts in this release

- `pivaan/`: application
- `ops/alerts.yml`: alert rules
- `deploy/`: environment templates
- `docs/`: runbook, deployment guide, safety, webhooks, migrations, thresholds, product, architecture
- `requirements.lock`: pinned runtime dependencies
- `SHA256SUMS`: checksums for every file in this release

## Sign-off

| Gate | Owner | Status |
|---|---|---|
| Staging approved for use | Engineering lead | |
| Production gates 1 to 12 | See `docs/DEPLOYMENT.md` | Open |
