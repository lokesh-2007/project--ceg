# Pi Vaani: Core Logic and Safety Controls

This document lists every control that protects money, customers, and the audit
trail, what it guards against, where it lives, and how it is tested.

## Principles

1. **Fail closed.** If the partner cannot be reached, a case's state is left unchanged.
   The system never guesses a payment's outcome.
2. **Humans can stop automation.** A single switch pauses all automatic reversals.
3. **Bounded damage.** Daily caps, attempt limits, and retry budgets limit how much
   can go wrong in one hour.
4. **Provable history.** Every decision and state change is audited and tamper-evident.

## Controls

| Control | Guards against | Where | Tests |
|---|---|---|---|
| Retry only transient partner errors | Repeating a rejected request, or wasting partner capacity | `psp.py`, `resilience.py` | `test_resilience.py` |
| Full-jitter exponential backoff, capped | Retry storms and clients retrying in lockstep | `resilience.py` | `test_resilience.py` |
| Per-call retry budget (3 attempts) | Unbounded load on a failing partner | `PSPGateway` | `test_resilience.py` |
| Circuit breaker with single half-open probe | Piling requests on a dead partner; slow recovery detection | `CircuitBreaker` | `test_resilience.py` |
| No retry on create payment | Double-charging if a create is retried | `PSPGateway.create_payment` | Design rule, reviewed |
| Leases with expiry on each case | Two workers acting on the same case; a crashed worker blocking a case forever | `service.py` (`_try_lease`, `_claim_batch`) | `test_leases.py` |
| `FOR UPDATE SKIP LOCKED` batch claim on PostgreSQL | Replicas fighting over rows | `service.py` (`_claim_batch`) | Four-process race test (see below) |
| Partner status unavailable → state unchanged | Recording a wrong outcome | `service.py` (`_tick_locked`) | `test_resilience.py` (indirectly) |
| Kill switch for automatic actions | Runaway automation while investigating | `safety.py`, `decision.py` (kill_switch gate) | `test_safety.py` |
| Merchant daily reversal cap | A single merchant's bad data causing mass reversals | `safety.py`, `decision.py` (merchant_daily_cap gate) | `test_safety.py` |
| Payer velocity check | Account takeover or burst abuse | `decision.py` (risk gate) | `test_flows.py` |
| Retap guard | Customer double-paying on a retap | `service.py` (`create_payment`) | `test_flows.py` |
| Idempotent actions (`rev:<case>`, `esc:<case>`) | Duplicate reversals or duplicate complaints | `service.py`, `actions` table | `test_flows.py` |
| Hard amount ceiling | Mistakes on very large amounts | `rules.py`, `decision.py` (amount gate) | `test_flows.py` |
| Final-status gate before reversal | Reversing a payment the partner has not confirmed as failed | `decision.py` (timing gate) | `test_flows.py` |
| Invariant checks after every sweep | Corrupted data, bugs, or tampering going unnoticed | `safety.py` | `test_safety.py` |
| Hash-chained audit with verification | Silent edits to decisions or history | `audit.py` | `test_integrity.py` |
| Tenant isolation (merchant keys, 404 on other tenants) | Data leaks between merchants | `api.py` | `test_api.py` |
| Hashed API keys, revocation, role checks | Key theft from the database; privilege misuse | `auth.py`, `api.py` | `test_auth.py`, `test_api.py` |
| Production configuration checks | Starting with simulator, weak secret, or SQLite in production | `config.py` | `test_config.py` |

## Partner resilience in practice

- **Transient failure** (timeout, temporary error): retried up to 3 times with jittered backoff.
- **Permanent failure** (rejected request, unknown payment): raised immediately, recorded on the action.
- **Three consecutive transient failures**: the breaker opens. Calls fail fast for the cooldown.
  After the cooldown, one probe is allowed. Success closes the breaker. Failure reopens it.
- **Breaker open**: the action is recorded as FAILED with the reason. The case stays in its
  current state and is tried again on a later tick.

## Operating the kill switch

```
POST /api/controls/automation  {"paused": true}     # pause all automatic reversals and escalations
POST /api/controls/automation  {"paused": false}    # resume
GET  /api/controls                                  # read the current state
```

While paused, every automatic action becomes NEEDS_APPROVAL. Ops can still approve
individual cases. Each switch change is written to the audit log with the operator's name.

## Invariant checks

After each sweep, and on demand through `GET /api/invariants`, the system checks:

- every case is in a known state,
- compensation is never negative,
- every deadline falls after the case was created,
- no case has more than one completed reversal.

A violation is logged as an error and written to the audit log. It indicates a bug or tampering.

## Multi-replica safety, tested

Four separate processes claimed 200 cases from one PostgreSQL database while holding
their leases. Result: 200 claims, 200 unique cases, 0 duplicates.

## What inspired these controls

These ideas were taken from public material on retry design, circuit breakers,
idempotency keys, and Postgres work queues. The implementations here are original.

- Full-jitter backoff and retry budgets: common retry guidance.
- Circuit breaker with half-open probing: standard resilience pattern, several open-source libraries.
- Lease-based claiming with `FOR UPDATE SKIP LOCKED`: Postgres-as-queue patterns.
- Idempotency keys for money movement: payment API practice.

## Gaps resolved in this stage

- **Circuit breaker shared across replicas.** State lives in the `partner_circuit` table.
  Each transition is one conditional UPDATE, and a half-open probe is claimed atomically.
  A crashed probe expires, so the circuit cannot stay stuck.
- **Partner timeouts on create.** Payments are written as intents before the partner call.
  Partner create is idempotent on the payment ID, so retries are safe. Recovery runs through the
  normal sweep. Intents that stay unconfirmed for 15 minutes are listed for ops review.
- **Single operator resuming automation.** Resume is a two-step process. The second operator
  must differ from the first. Requests expire after an hour.
- **Hardcoded thresholds.** Breaker settings, the daily cap, and the stuck threshold are
  configuration values.
- **Simulator in production.** Production refuses to start without a real partner adapter.

## Core logic added in the latest stage

- **Reused idempotency keys with different details are refused (409).** Each payment stores a fingerprint of
  its business content. Before this, a reused key silently returned the old payment.
- **Ops can void an unconfirmed intent, but only with written evidence,** and never a payment the partner has
  confirmed.
- **Late reversals create a compensation entry** that stays owed until a bank reference is recorded.
- **Complaints are withdrawn when the money comes back.** They are not left live.
- **Reconciliation findings are tracked** until an operator resolves each one with a note.
- **Retention** redacts payer tokens on closed cases after the configured period.
- **Customers see how a case ended.** A closed case shows completed or refunded, not just "closed".

## API hardening (latest stage)

- **Rate limiting per API key**, fixed window of one minute, counters in the database so every replica
  shares the count. Default 120 requests per minute (`PIVAAN_RATE_LIMIT_PER_MINUTE`). Over the limit returns 429.
- **Body size limit.** 64 KB by default. The reconciliation upload allows 6 MB. Oversized requests return 413
  before the body is read.
- **Keyset pagination** for case lists, so no page is skipped or repeated, even while cases are being added.
  Limit is capped at 200.
- **Security headers** on every response: no MIME sniffing, no framing, no referrer, no caching of responses,
  and a content security policy. The dashboard needs inline script and style, so the policy allows those.
- **Errors reveal nothing.** Unexpected exceptions are logged with the request ID and returned as a generic 500.

## Remaining gaps

- **Thresholds are still estimates.** They need tuning on real traffic.
- **Stale intents still need a person.** Ops can void one with evidence, but only the partner can say whether
  the customer was debited.
- **Working-day and holiday rules are not modelled.** Deadlines use calendar days. Confirm with counsel and
  the current RBI text whether any reversal window counts working days only.
- **No partner adapter yet.** By design, this is the next step.

## Hardening added in 2.4

- **Log redaction.** Every log message and traceback is passed through `logging_setup.redact`. It removes API keys
  (`pvk_...`), bearer tokens, signature, token and secret values, UPI payer addresses, and long account-like numbers.
  Redaction is a backstop, not a licence to log those values. Do not log them in the first place.
- **API key rotation.** `auth.rotate_key` issues a replacement with the same role and scope, then revokes the old key.
  Keys are checked for format before any database lookup. Log `auth.fingerprint(key)`, never the key.
- **Partner URL guard (SSRF).** The partner adapter refuses URLs with embedded credentials, cloud metadata hosts,
  link-local and reserved addresses. Loopback and private addresses are refused unless
  `PIVAAN_PARTNER_ALLOW_PRIVATE=1`, which production rejects. Hostnames are not resolved by the application; block
  private DNS answers in egress policy (a deployment control, not verified in code).
- **Reply size cap.** Partner replies over 64 KB are refused as permanent errors.
- **Production partner settings.** An https partner URL and a partner API key are both required.

## Audit payloads (2.5)

Audit rows are permanent and hash-chained, so they are scrubbed before they are written. Every string value passes
through the same redaction as logs. Numbers and booleans are unchanged. The trade-off: a 9 to 18 digit number inside a
string is redacted, so identifiers that look like account numbers should not be stored as bare digit strings.

## Action gates and in-flight reversals (2.8)

Before any reversal or escalation is issued, the tick checks four things, in this order:
1. The partner's current status, polled or taken from a signed terminal webhook. A terminal webhook is final.
2. Whether a reversal is already in flight (action row PENDING). If it is, the case waits: no second reversal request,
   no escalation. This prevents a double refund when a partner does not honour idempotency keys.
3. The decision gates in `decision.py`: actor authority, confidence floor, timing, amount ceiling, kill switch, velocity
   and merchant caps. Any failed gate holds the action for approval.
4. The idempotency key for the action (`ACTION_KEYS`), so a completed action is never repeated.

Trade-off: an in-flight reversal that the partner never confirms holds its case until ops resolve it. The alert
`PivaanReversalStuckInFlight` and RUNBOOK section 15 cover this.

## Audit integrity (2.8)

The hash chain detects an edited row. It does not detect a full rewrite with recomputed hashes. To catch that, publish
`audit.sign_head(secret, head)` outside the database on a schedule, with the secret held outside the database too.
`audit.verify_head` then checks any later head against the published signature. Test: `tests/test_audit_integrity.py`.

2.10 makes this operational: `pivaan/audit_anchor.py` publishes signed anchors (row count, head hash, HMAC) to an append-only
file, and `check` verifies every anchor against the live chain. A full rewrite changes the anchored row's hash, so it fails the
check. Run daily per RUNBOOK section 16. The protection is only active once that job runs and the anchors file is stored off-host.
