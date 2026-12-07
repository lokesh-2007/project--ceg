# Pi Vaani: Handoff after 2.6 (CI health and fail-closed deployment)

Baseline: our working copy after 2.5. The uploaded `pivaan-v2-2.6-wip.zip` was not present, so this stage started from our own
copy. Read HANDOFF-2.5.md and HANDOFF-2.4.md first. Nothing here is released.

Version label: the archive is named `pivaan-v2-2.8-wip.zip` as requested, but the content is the 2.6 update. The code still
reports `__version__ = "2.1.0"` and the changelog top entry is 2.6.0 (in progress). No 2.7 or 2.8 work exists in this archive.

## 1. What changed

| Area | Change | Verified how |
|---|---|---|
| CI | chaos runs in CI; alert rules checked with pinned promtool; compose smoke test against /api/health; job timeouts; least-privilege permissions | `tests/test_ci.py` (9 tests) |
| Deployment | production compose now requires webhook secret, partner URL and partner API key (previously it would fail on start) | `tests/test_ci.py` |
| Dev overlay | `docker-compose.ci.yml`, development mode with simulator, for smoke tests only | `tests/test_ci.py` |
| Runbook | section 14: deployment variables and smoke test | reviewed |
| Handoff 2.5 | PostgreSQL test variable corrected (embedded pgserver); test totals corrected | reviewed |

Verified here (stand-in runner, not pytest): 174 distinct tests pass across all non-FastAPI files, chaos 9/9.
One FastAPI-only test is not run here (`test_production_refuses_to_start_without_a_partner_adapter`).

## 2. Correction to earlier handoffs

The test totals in HANDOFF-2.4 (231) and HANDOFF-2.5 (239) double-counted files that were listed explicitly and also matched
the file pattern. The correct distinct count is 174 (non-FastAPI). Treat those earlier totals as withdrawn.

## 3. Not done in 2.6, with reasons

- **service.py decomposition** into transition, decision and reconciliation modules. Still deferred: it needs the full gate
  green first, and the FastAPI and PostgreSQL runs cannot happen in this sandbox.
- **api.py validation, error shape, idempotency on every mutating route, and scope enforcement review.** Needs FastAPI tests.
- **auth.py / webhooks.py / http_psp.py review for new gaps.** The 2.4 changes were checked again by reading, but no new
  defects were found that could be fixed and verified here without FastAPI.
- **Lease fencing and migration rollback (A10).** Needs PostgreSQL concurrency runs.
- **safety.py and complaints.py.** Read only; no changes.
- **Image build and smoke test have never run.** The `docker` and `smoke` jobs are untested. They are the most likely CI failures.

## 4. Risks and open items

1. Nothing since 2.2 has been run in CI. Expect failures on the first real run, particularly in the FastAPI tests and the Docker
   smoke job.
2. The `smoke` job uses placeholder secrets and a `.invalid` partner URL in development mode. Confirm the health route returns 200
   without a partner, otherwise the job will fail for a reason unrelated to the code.
3. `promtool` image tag `v2.54.1` is pinned but not verified to exist in the registry from this sandbox. If the pull fails, pick a
   current tag.
4. The out-of-order webhook alert threshold (more than 10 per hour) is a guess.
5. Webhook alert counts depend on rows never being deleted (retention, B3).

## 5. Verification commands

Run in a networked environment, in this order:

```bash
pip install -r requirements-dev.txt
PYTHONPATH=. pytest -q                                   # includes PostgreSQL variants via pgserver
PYTHONPATH=. python scripts/chaos.py                     # must report 9/9
python scripts/demo.py > /dev/null
docker run --rm -v "$PWD/ops:/ops" --entrypoint promtool prom/prometheus:v2.54.1 check rules /ops/alerts.yml
docker build -t pivaan:ci .
export POSTGRES_PASSWORD=ci-only-password PIVAAN_TOKEN_SECRET=ci-token-secret-not-for-production-use-000000 \
       PIVAAN_WEBHOOK_SECRET=ci-webhook-secret-not-for-production-use-0000 \
       PIVAAN_PARTNER_URL=https://partner.ci.invalid PIVAAN_PARTNER_API_KEY=ci-placeholder
docker compose -f docker-compose.yml -f docker-compose.ci.yml up -d --build --wait
curl -fsS http://localhost:8000/api/health
docker compose -f docker-compose.yml -f docker-compose.ci.yml down -v
```

## 6. Next stage, in order

1. Run section 5 and send the results. Fix CI failures before any new feature work.
2. api.py: one error shape, validation and idempotency keys on mutating routes, scope checks on every route.
3. service.py decomposition, with chaos and the full suite green before and after each extraction.
4. A10 migration rollback and lease fencing, verified on PostgreSQL 16.
5. Confirm webhook row retention (B3) before relying on the webhook alerts.

## 7. Do not

- Do not start the service.py split before the full gate is green.
- Do not use `docker-compose.ci.yml` in any real deployment.
- Do not loosen the production config checks to make the smoke job pass. Fix the overlay instead.
