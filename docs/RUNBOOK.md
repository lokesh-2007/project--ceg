# Pi Vaani Operations Runbook

For the on-call operator. Each procedure lists the trigger, the steps, and what to check afterwards.
All actions below use an ops API key. Create one with `scripts/create_key.py --role ops`.
Keep at least two ops keys issued to different people, because resuming automation needs two.

## 1. Pause all automation

**Trigger:** a bad decision pattern, a partner incident, or a suspected bug in the decision logic.

1. `POST /api/controls/automation` with `{"paused": true}`.
2. Confirm with `GET /api/controls`: `automation_paused` must be `true`.
3. Cases still move through their states. Automatic reversals and escalations now wait for approval.

Pausing takes effect on the next tick. No deploy is needed.

## 2. Resume automation (two operators)

1. Operator A: `POST /api/controls/resume/request`.
2. Operator B, using a different key: `POST /api/controls/resume/confirm`.
3. The request expires after one hour. If it expires, start again.

The system refuses confirmation by the same key that requested it (403).

## 3. A case needs a human decision

1. `GET /api/cases/{id}` shows the latest decision and its gates. A `needs approval` gate names the reason.
2. If the reason is the payer-velocity or daily-cap gate, check whether the activity is legitimate.
3. To approve: `POST /api/cases/{id}/approve` with `{"approver": "<name>"}`. The case is then re-evaluated.

## 4. Payments stuck as intents

**Trigger:** `GET /api/intents/stale` returns entries.

An intent means the partner never confirmed creation of the payment. Recovery retries
automatically on each sweep. A stale intent (older than 15 minutes) is still unconfirmed.

1. Check the partner directly for the `payment_id`. Use the partner's own tools, not ours.
2. If the partner has a payment for it, the next sweep will confirm the intent once the partner
   can be reached. Check the case afterwards.
3. If the partner has no record, the customer was not debited. Record the decision in the case
   notes and tell the merchant.
4. Do not create a new payment for the same customer until this is resolved, because the retap
   guard will block it.
5. To close it: `POST /api/intents/{payment_id}/void` with `{"note": "<evidence>"}`. The note must name the
   evidence (for example, the partner statement line showing no record). Voiding is refused for any payment
   the partner has confirmed. The case closes and the action is audited under your name.

## 5. Partner circuit is open

**Trigger:** `GET /api/partner/circuit` shows `state: open`, or many actions show "circuit is open".

1. Check the partner's status page and your partner contact.
2. The breaker probes once after `PIVAAN_BREAKER_RESET_SECONDS`. Watch for `state: closed`.
3. Cases are not changed while the circuit is open. They are retried later. No money moves without a confirmed partner status.

## 6. Invariant violation

**Trigger:** an error log `invariant violations detected`, or `GET /api/invariants` returns entries.

This means a bug or tampering, not a business event.

1. Pause automation (procedure 1) before investigating.
2. Read the violation list. Each names a check and a case.
3. Verify the audit chain: `GET /api/audit/verify`. If it reports a broken record, preserve the database and escalate to engineering.
4. Do not edit rows by hand. Fix through a code change and a migration.

## 7. Settlement reconciliation

1. Obtain the partner settlement file for the day as CSV (`psp_ref, amount_paise, status, settled_on`).
2. `POST /api/reconciliation/runs` with `{"csv": "..."}`.
3. Review each finding category:
   - `CREDITED_BUT_OPEN`: the partner credited it but our case is still open. Check whether reversal is needed.
   - `FAILED_BUT_SUCCESS`: the partner says failed, but our case says success. Escalate.
   - `AMOUNT_MISMATCH`: escalate to finance.
   - `UNKNOWN_TO_LEDGER`: a partner payment we never recorded. Check the intent path.
   - `MISSING_FROM_SETTLEMENT`: the partner says success, but the file omits it. Ask the partner.
4. Reconciliation never moves money. Every run is stored and audited.

## 8. Rotating or revoking keys

Revocation is immediate. Revoke by setting `revoked_at` on the key. Re-issue with `scripts/create_key.py`.
Keys are shown once and stored as hashes. If a key may be exposed, revoke it at once.

## 8b. Compensation owed

Compensation is calculated automatically when a late reversal happens. It is not paid automatically by Pi Vaani.

1. `GET /api/compensation?status=OWED` lists amounts the bank must credit to the customer.
2. After the bank credits the customer, record the transfer reference:
   `POST /api/compensation/{entry_id}/credit` with `{"reference": "<bank reference>"}`.
3. A reference is required, and each entry can be marked credited once.

Check `pivaan_compensation_owed_paise` on the dashboard. It should not grow for long.

## 8c. Reconciliation findings

Each disagreement from a reconciliation run becomes an open finding.

1. `GET /api/reconciliation/findings` lists open findings.
2. Investigate each one. Then `POST /api/reconciliation/findings/{id}/resolve` with a note of at least 10 characters
   that says what was found and what was done.
3. A finding can be resolved only once. The resolution is audited.

## 8d. Data retention

`POST /api/maintenance/redact` replaces the payer token on closed cases older than `PIVAAN_RETENTION_DAYS`
(default 365). Audit records keep no VPA, so they are unaffected. Run it on a schedule once legal review
confirms the retention period. The retention period is a legal decision, not an engineering default.

## 9. Deploys

- Migrations run automatically at startup and are recorded in `schema_migrations`. Back up the database before deploying a new migration.
- Run one replica until the partner adapter is in place. Multiple replicas are safe with leases, but
  test them in staging first.
- Production will not start without a partner adapter. This is intentional.

## 10. Monitoring

Scrape `GET /api/metrics` with an ops key. Alert on:
- `pivaan_invariant_violations > 0` (page immediately; follow procedure 6),
- `pivaan_partner_circuit_open == 1` for more than 5 minutes (procedure 5),
- `pivaan_intents_unconfirmed > 0` for more than 15 minutes (procedure 4),
- `pivaan_automation_paused == 1` outside an incident (someone forgot to resume),
- a rising `pivaan_webhooks_total{result="unknown_reference"}` (partner sending references we do not know).

Before any change to decision logic, run `python scripts/chaos.py`. It must report every scenario as passing.

## 11. API limits

- A client over its rate limit gets 429. Ops keys share the limit with their own requests, so a script that polls
  `/api/cases` can lock out a human operator. Use the cursor and a lower polling rate, or raise
  `PIVAAN_RATE_LIMIT_PER_MINUTE` deliberately.
- Lists are paginated. Pass `next_cursor` back as `cursor` to get the next page.
- A 500 response contains a `request_id`. Give that ID to engineering to find the full log entry.

## 12. Daily stale intent report

**Purpose:** a file ops can work through each morning, instead of hunting for stale intents.

Run once a day, after the business day starts (for example 09:00 IST):

```bash
PIVAAN_DATABASE_URL=postgresql://... python scripts/stale_intents_report.py --out /secure/reports/stale-$(date +%F).csv
```

Or, with an ops key, `GET /api/intents/stale.csv`. Both return the same columns:
`payment_id, case_id, merchant_id, amount_paise, created_at, age_minutes`. Payer identity is not included.

The report is read-only. For each row, follow procedure 4. Unconfirmed intents older than 15 minutes
are included; use `--older-than` to change the threshold.

## 13. Tunable thresholds

Each value below is read from the environment at startup. Changing one takes effect on the next restart.
Defaults equal the values the decision policy was tested with (`POLICY_VERSION` 2026-11.1), so an unset
variable never changes behaviour. Every change must be recorded in the table below with the date, the
value, and the reason, and the chaos suite must pass with it.

| Variable | Default | What it controls | Why this default |
|---|---|---|---|
| `PIVAAN_STUCK_AFTER_SECONDS` | 120 | Pending time before STUCK | Partner settlement is usually seconds; 2 minutes separates slow from missing |
| `PIVAAN_BREAKER_FAILURES` | 3 | Consecutive failures that open the partner circuit | Three failures in a row is unlikely to be noise |
| `PIVAAN_BREAKER_RESET_SECONDS` | 30 | Cooldown before one probe | Short enough to recover fast, long enough not to hammer a struggling partner |
| `PIVAAN_MERCHANT_DAILY_REVERSAL_CAP` | 50 | Automatic reversals per merchant per day before approval is needed | Placeholder: tune on real volume |
| `PIVAAN_RETAP_WINDOW_SECONDS` | 120 | Same payer, merchant and amount inside this window are blocked | Covers a double tap and a quick retry |
| `PIVAAN_RISK_WINDOW_SECONDS` | 600 | Window for counting a payer's payments | Ten minutes catches a burst without catching normal use |
| `PIVAAN_RISK_MAX_PAYMENTS` | 5 | Payments per payer in the window before human approval | Placeholder: tune on real velocity data |
| `PIVAAN_RATE_LIMIT_PER_MINUTE` | 120 | API requests per key per minute (sliding window) | Generous for ops tooling; see section 11 |

**Not configurable, by design:** the reversal windows (calendar days, pending compliance decision B4), the
confidence floor, the hard amount ceiling, and the reversal attempt limit. These are part of the decision
policy. Changing them requires a `POLICY_VERSION` bump and a chaos run.

### Threshold change log

| Date | Variable | Old | New | Reason | Owner |
|---|---|---|---|---|---|
| | | | | | |

## Key numbers

| Setting | Default | Meaning |
|---|---|---|
| Stuck after | 120 s | Pending time before a case is marked STUCK |
| Intent stale after | 900 s | Unconfirmed intents are listed for ops |
| Lease | 60 s | How long a worker holds a case |
| Breaker failures | 3 | Consecutive partner failures that open the circuit |
| Breaker reset | 30 s | Cooldown before one probe is allowed |
| Daily reversal cap | 50 per merchant | Automatic reversals beyond this need approval |
| Resume request expiry | 1 hour | Time a resume request stays valid |
| Retap window | 120 s | Same payer, merchant and amount blocked inside this |
| Payer velocity | 5 payments per 600 s | More than this needs approval |
