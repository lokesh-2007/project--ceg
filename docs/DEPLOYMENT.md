# Deployment Guide

Two environments are defined. Each has its own rules, enforced at startup by `pivaan/config.py`.

| Environment | Purpose | Real money | Simulator | Clock | Status |
|---|---|---|---|---|---|
| `staging` | Testing, demonstrations, operator training | No | Allowed | Real time | **Ready to deploy** |
| `production` | Live payments | Yes | Forbidden | Real time | **Blocked** (see gates below) |

The application refuses to start in production until a partner adapter exists. That refusal is intentional.

## 1. Staging: step by step

### Prerequisites
- A container host with Docker Engine 24+ and Compose v2.
- A secrets store, or a root-only file on the host, for the values below.
- Outbound access is not needed. Staging uses the simulator.

### Steps
1. **Create the environment file** (never commit it):
   ```bash
   cp deploy/env.staging.example deploy/env.staging
   # Replace every CHANGE_ME. Generate secrets with:
   python -c "import secrets; print(secrets.token_urlsafe(32))"
   ```
   The token secret and the webhook secret must differ. Each must be at least 32 characters.
   `POSTGRES_PASSWORD` must match the password inside `PIVAAN_DATABASE_URL`.

2. **Build and start:**
   ```bash
   docker compose --env-file deploy/env.staging up -d --build
   docker compose ps          # app and db must show "healthy" or "running"
   docker compose logs app    # look for "applied migration" lines and no ConfigError
   ```

3. **Create operator and merchant keys.** Keys are shown once. Store them in the team password manager.
   ```bash
   docker compose exec app python scripts/create_key.py --role ops --name "<your name>"
   docker compose exec app python scripts/create_key.py --role merchant --merchant "<merchant id>" --name "<merchant name>"
   ```

4. **Run the smoke test** from outside the host:
   ```bash
   python scripts/smoke.py --base-url http://<host>:8000 --ops-key <ops key>
   ```
   Every check must pass. A failure blocks the deployment until it is understood.

5. **Open the consoles:** `/ops` for operators and `/merchant` for merchants.

### Staging backups
Schedule a backup, then verify that it restores. A backup that has never been restored is not a backup.
```bash
docker compose exec app python scripts/backup_db.py backup --url "$PIVAAN_DATABASE_URL" --out /tmp/pivaan.dump
# Restore into a scratch database (name must start with "scratch") and check the schema and audit chain:
docker compose exec app python scripts/backup_db.py verify --dump /tmp/pivaan.dump --scratch-url "<scratch url>"
```

### Upgrading staging
1. Take a backup (above).
2. `docker compose --env-file deploy/env.staging up -d --build`. Migrations apply on start.
3. Run the smoke test, then `python scripts/chaos.py` against the new image.
4. If anything fails, follow `docs/MIGRATIONS.md`, "Rollback procedure".

## 2. Production gates

Production stays blocked until every gate below is closed. `scripts/preflight.py` checks the ones it can.

| # | Gate | Owner | How it is checked | Status |
|---|---|---|---|---|
| 1 | Real partner adapter implemented and passing the contract suite | Engineering with partner | `PIVAAN_PARTNER_ADAPTER` set; `tests/contract/` run against it | **Open** (needs partner sandbox) |
| 2 | Partner sandbox end-to-end test (chaos scenarios run against the sandbox) | Engineering | Recorded test report | **Open** |
| 3 | Legal opinion on the instruction-only model | Counsel | `PIVAAN_LEGAL_SIGNOFF=approved` set after review | **Open** |
| 4 | Retention period decided by compliance | Compliance | `PIVAAN_RETENTION_CONFIRMED=yes` set after decision | **Open** (365 is a placeholder) |
| 5 | Working-day vs calendar-day reversal windows confirmed against current RBI text | Compliance | Written confirmation in the release record | **Open** |
| 6 | Staging soak: at least two weeks of staging with no invariant violations or unexplained alerts | Engineering | Metrics history and alert log | **Not started** |
| 7 | Penetration test with findings fixed or accepted | Security | Signed report | **Open** |
| 8 | Docker image built and scanned in CI, not only locally | Engineering | CI run recorded | **Open** (job written, never run) |
| 9 | Managed PostgreSQL with automated backups and tested restores | Platform | Restore test report | **Open** |
| 10 | Alert rules loaded in production monitoring and routed to on-call | Platform | Alert test fired and received | **Open** |
| 11 | Operator training and runbook dry run completed | Operations | Attendance and dry-run notes | **Open** |
| 12 | Customer wording reviewed in every language offered | Product | Review record | **Open** (English only) |

Run `scripts/preflight.py` with the production environment before each attempt. It must report every check passing.

## 3. Operating roles

- **Operators** hold `ops` keys. They can pause automation, approve flagged actions, void unconfirmed payments, and resolve findings.
- **Merchants** hold `merchant` keys. They see only their own payments, in plain language.
- Pausing needs one operator. Resuming needs two different operators.
- Revoke a key the moment it may be exposed. Revocation is immediate.

## 4. Known limits at this version

- One application worker per replica is recommended. Leases make replicas safe, but the sweeper is in-process.
- The consoles were checked in a DOM (jsdom) against a live staging server: 15 checks covering rendering, clicks,
  server state changes, merchant information filtering, and script errors. This is not a real browser. It does not
  apply the content security policy or render layout. Run a manual pass in Chrome and Firefox before training.
- Docker has not been run in the build environment. The first CI run is the first real verification of the image.
- No partner is connected, so no real payment flows through this system.
