# Migrations and Recovery

Migrations are forward-only in code. Each one runs in one transaction and is recorded in `schema_migrations`.
Code does not include automatic downgrades, for two reasons. SQLite before 3.35 cannot drop columns, and
downgrade scripts run against live money data are a larger risk than the migration they undo.

## Rule before any migration in production

1. Take a full database backup and confirm it restores (restore to a scratch database and run `scripts/preflight.py` against it).
2. Stop the application or ensure only one replica is running.
3. Apply the new version. Migrations run on startup.
4. Run `scripts/preflight.py`. Then run `python scripts/chaos.py` against staging.

## Migration catalogue

| Version | Name | Adds | Recovery if the release must be rolled back |
|---|---|---|---|
| 1 | core schema, audit, outbox, api keys | All core tables | Restore backup. Never drop these tables. |
| 2 | reconciliation runs | `reconciliation_runs` | Table can be dropped safely; it holds reports only. |
| 3 | case leases and operational controls | `cases.lease_owner`, `cases.lease_until`, `controls` | Leases can be cleared (`UPDATE cases SET lease_owner=NULL, lease_until=NULL`). Dropping columns requires restore. |
| 4 | payment intents, shared breaker | `payments.status`, `payments.partner_params`, `partner_circuit` | Intents must be resolved before rollback (see RUNBOOK 4). Breaker table can be dropped. |
| 5 | signed webhooks | `webhook_events`, `payments.partner_status` | Event history is audit evidence. Keep the table; restore if removal is required. |
| 6 | fingerprints, compensation, findings | `payments.request_hash`, `complaints.withdrawn_at`, `compensation_entries`, `reconciliation_findings` | Compensation and findings are financial and compliance records. Do not drop; restore from backup. |
| 7 | rate-limit counters | `rate_limits` | Safe to drop. Rate limiting falls back to no counters. |

## Rollback procedure

1. Put the platform in read-only maintenance (stop the API; leave the database running).
2. Pause automation (`POST /api/controls/automation`) before stopping if you can reach the API.
3. Restore the pre-migration backup into the production database, or into a new database and repoint the configuration.
4. Deploy the previous application version. It must not start if the database is ahead of it; confirm the version check fails loudly rather than running against an unknown schema.
5. Reconcile any payments and events created after the backup point. Use `POST /api/reconciliation/runs` with the partner's statement for the gap period.
6. Record the rollback in `CHANGELOG.md` with the time window lost.

## Known constraint

Partner statements are the source of truth for money. Any gap between the backup point and the rollback must be
reconciled against them before the system resumes automatic action.
