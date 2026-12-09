# Pi Vaani: Handoff after 2.10 (audit anchoring)

Baseline: `pivaan-v2-2.9-wip.zip`, unpacked from our working copy. Read HANDOFF-2.9.md first. Nothing is released.
`__version__` is still `2.1.0`, unchanged until release.

## 1. What changed

- `pivaan/audit_anchor.py`: `publish` appends a signed anchor (count, head hash, HMAC) to an append-only file and refuses a
  broken chain. `check` verifies the live chain and every anchor. A full rewrite with recomputed hashes fails the check.
- `scripts/audit_anchor.py`: CLI for scheduled `publish` and `check`. Exit 1 on any problem.
- `docs/RUNBOOK.md` section 16 (daily job, incident handling, secret rotation); `docs/SAFETY.md` updated.
- Tests: `tests/test_audit_anchor.py` (7 tests). Ran end to end on a demo database: clean check passes; a single edited row fails.

Verified here (stand-in runner, not pytest): 190 distinct tests pass across all non-FastAPI files; chaos 9/9. One FastAPI-only
test (`test_production_refuses_to_start_without_a_partner_adapter`) and all of `tests/test_hardening.py` (it imports FastAPI) are
not run here. The anchor CLI was run end to end on a demo database.

## 2. Limits, stated plainly

- Protection is active only when the daily job runs and the anchors file is copied to storage the DB administrator cannot write.
  Without that, the anchor is a file on the same host an attacker can also change.
- An attacker who holds both the anchor secret and the database can forge a valid anchor. The secret must live outside the database host.
- `check` reports `chain_rows` as the count up to the break when the chain is broken. Do not read it as the total row count.
- Anchors cover history up to the time each anchor was published. Rows added after the last anchor are not covered yet.

## 3. Not done, with reasons

- service.py decomposition and moving the in-flight check into `decision.py` or `actions.py`. Still deferred until the full gate is green.
- api.py validation, error shapes and scope checks. Needs FastAPI tests.
- Lease fencing and migration rollback (A10). Needs PostgreSQL concurrency runs.
- A scheduled CI or cron definition for the anchor job. The schedule belongs to ops, because the secret and the storage target are not in this repo.
- DNS rebinding for the partner URL; egress policy.

## 4. Verification commands

```bash
pip install -r requirements-dev.txt
PYTHONPATH=. pytest -q                                    # full suite, including FastAPI tests
PYTHONPATH=. python scripts/chaos.py                      # must report 9/9
python scripts/demo.py > /dev/null
python scripts/audit_anchor.py publish /secure/anchors.jsonl   # with PIVAAN_DATABASE_URL and PIVAAN_AUDIT_ANCHOR_SECRET set
python scripts/audit_anchor.py check /secure/anchors.jsonl
docker run --rm -v "$PWD/ops:/ops" --entrypoint promtool prom/prometheus:v2.54.1 check rules /ops/alerts.yml
```

## 5. Next stage, in order

1. Run section 4 in a networked environment and fix failures before any new feature work.
2. Ops: schedule `publish` and `check` daily, and set up off-host write-once storage for the anchors file.
3. Move the in-flight reversal check and `_reversal_in_flight` into `decision.py` or `actions.py`; continue the `service.py` split with chaos green.
4. api.py: error shape, validation, idempotency keys, scope checks on every route.
5. A10 migration rollback and lease fencing on PostgreSQL 16.

## 6. Do not

- Do not store the anchor secret in the database or on the database host.
- Do not repair a broken chain in place. Preserve evidence first.
- Do not split `service.py` before the full gate is green.
