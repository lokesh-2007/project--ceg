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

Informational metrics, for dashboards and not for paging:
- `pivaan_cases{state}` and `pivaan_cases_open`: case load by state. A growing `STUCK` or `OVERDUE` count is a
  signal to check the partner and the sweep schedule, not a page by itself.
- `pivaan_compensation_owed_paise`: compensation owed to merchants and customers, not yet paid. Review weekly.
- `pivaan_findings_open`: reconciliation findings awaiting a human (see procedure for findings).
- `pivaan_webhooks_total{result}`: all partner events by outcome. `conflict` and `out_of_order` are alerted above.

Before any change to decision logic, run `python scripts/chaos.py`. It must report every scenario as passing.

## 11. API limits

- A client over its rate limit gets 429. Ops keys share the limit with their own requests, so a script that polls
  `/api/cases` can lock out a human operator. Use the cursor and a lower polling rate, or raise
  `PIVAAN_RATE_LIMIT_PER_MINUTE` deliberately.
- Lists are paginated. Pass `next_cursor` back as `cursor` to get the next page.
- A 500 response contains a `request_id`. Give that ID to engineering to find the full log entry.

## 12. Rotating an API key

Run `auth.rotate_key(conn, old_key)` from a trusted shell. The new key is printed once and the old key stops working
immediately. Hand the new key to the holder over a secure channel, then record the fingerprint (`auth.fingerprint`)
in the change log. If the old key may have leaked, rotate first and investigate second.

## 13. Reviewing set-aside partner events

Webhook rows with result `conflict` or `out_of_order` were stored and not applied (see WEBHOOKS.md). Review them daily:
`SELECT event_id, result FROM webhook_events WHERE result IN ('conflict','out_of_order')`. Each conflict means the
partner's status contradicts ours. Decide whether to escalate to the partner before any manual change.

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

## 14. Deploying the stack

`docker-compose.yml` is production-shaped and fails closed. It refuses to start unless these are set in the environment:
`POSTGRES_PASSWORD`, `PIVAAN_TOKEN_SECRET` (32+ characters), `PIVAAN_WEBHOOK_SECRET` (32+ characters),
`PIVAAN_PARTNER_URL` (https) and `PIVAAN_PARTNER_API_KEY`. Until a partner is named (HANDOFF-NEXT.md B1), the stack
cannot start in production, which is intended.

For a smoke test without a partner, use the development overlay. It is for CI and local checks only:

    docker compose -f docker-compose.yml -f docker-compose.ci.yml up -d --build --wait
    curl -fsS http://localhost:8000/api/health
    docker compose -f docker-compose.yml -f docker-compose.ci.yml down -v

CI runs this as the `smoke` job, with placeholder values in the environment.

## 15. Reversals in flight

When the partner accepts a reversal but does not confirm it, the action is recorded as PENDING. Pi Vaani does not
request that reversal again, and does not file an escalation for that payment. The case waits for the partner's
confirmation, which arrives through the status poll on each tick or a signed webhook.

`pivaan_reversals_in_flight` counts these. The alert `PivaanReversalStuckInFlight` fires after 2 hours.

To investigate: list the PENDING REVERSAL rows, check the partner's dashboard for each psp_ref, and confirm whether the
reversal was processed. If the partner confirms, the next tick closes the case. If the partner says it failed, raise it
with the partner and do not retry from Pi Vaani without their written confirmation.

## 16. Audit anchoring (daily)

Run `scripts/audit_anchor.py publish <anchors-file>` once a day from a host other than the database host, with
`PIVAAN_AUDIT_ANCHOR_SECRET` (32+ characters, held outside the database). Then copy the anchors file to write-once storage
that the database administrator cannot modify.

Run `scripts/audit_anchor.py check <anchors-file>` on the same schedule. Exit code 1 means the chain or an earlier anchor no
longer matches. Treat that as a security incident: preserve both the database and the anchors file, and do not repair the
chain in place.

Rotating the anchor secret: publish a final anchor with the old secret, record the switch in the change log, then start
publishing with the new secret. Keep the old secret to verify old anchors.
