# Pi Vaani v2: Architecture

## Purpose

Pi Vaani helps when a UPI-style payment is debited but not credited, or hangs
in a pending state. It tracks each case against the regulatory reversal
deadline, decides deterministically which action may run, drives the partner
through a narrow adapter, drafts complaints, and keeps a tamper-evident record.

## Principles

1. **Never moves money.** Reversals happen only through the partner's own API
   or the bank's auto-reversal. Pi Vaani instructs and tracks; it does not hold funds.
2. **Recommend, then decide.** The recommender proposes (action, confidence,
   reasons). Plain, versioned gates decide PROCEED, NEEDS_APPROVAL, WAIT, or BLOCK.
3. **Explicit state machine.** Every legal transition is listed in `rules.TRANSITIONS`.
   Anything else raises `InvalidTransition`.
4. **Time is an input.** Deadlines come from the clock abstraction, so the same
   logic runs in production, in tests, and in a demo with a fast-forward button.
5. **Idempotent actions.** Each action has a stable key (`rev:<case>`, `esc:<case>`).
   A DONE action is never repeated.
6. **Auditable.** Transitions, decisions, and failed actions are written to a
   hash-chained audit log in the same transaction as the state change.
7. **Privacy by design.** Payer VPAs are stored as keyed HMAC tokens. Raw VPAs are never persisted.

## Components

| Module | Responsibility |
|---|---|
| `clock.py` | System and manual clocks, IST offset |
| `rules.py` | States, transitions, reversal windows (T+1 P2P, T+5 merchant), limits, compensation |
| `psp.py` | Partner adapter protocol and `SimulatedPSP` with fault modes |
| `decision.py` | Recommender (`recommend`) and gates (`evaluate`), policy version |
| `service.py` | Payments, retap guard, tick/sweep, approvals, actions, reads, outbox drain |
| `complaints.py` | Complaint draft citing the RBI circular and the compensation rule |
| `audit.py` | Hash-chained log, verification, head anchoring |
| `db.py` | Schema and `BEGIN IMMEDIATE` transaction helper |
| `api.py` | FastAPI routes and the static dashboard |

## Case lifecycle

```
PENDING --(timeout)--> STUCK --> SETTLED --> CLOSED
   |                               ^
   +--(final FAILED)--> DEBITED_NOT_CREDITED --> AWAITING_REVERSAL
                                                  |        |
                                     reversed <---+        +--(deadline passed)--> OVERDUE
                                        |                                             |
                                    REVERSED --> CLOSED        ESCALATED <--(complaint)+
```

## One tick, step by step

1. Read partner status (outside any DB transaction).
2. Apply facts and timers to the state machine (one transaction).
3. Recommend an action from state, partner status, deadline, and attempt count.
4. Skip if that action already succeeded.
5. Evaluate gates using the actor, amount, confidence, timing, and payer velocity.
6. Record the decision if it changed (one transaction).
7. On PROCEED, call the partner or generate the complaint, then record the outcome.

## Decision gates

| Gate | Passes when |
|---|---|
| authority | Actor is `system`, or a human approval is recorded |
| confidence | Recommender confidence ≥ 0.80 |
| timing | Reversal: partner status is FAILED. Escalation: deadline has passed |
| amount | Reversal amount is positive and ≤ Rs 20,000 |
| risk | Payer has ≤ 5 payments in 10 minutes. Above that needs approval |

Verdict: any hard failure → BLOCK. Risk-only failure → NEEDS_APPROVAL until ops approves. Otherwise PROCEED.

## Failure handling

- **Partner errors** are recorded on the action (attempts and last error) and retried on the next tick.
- **Repeated reversal failures** stop after three attempts and the case moves to OVERDUE once the deadline passes.
- **Escalation** creates a complaint draft. If the partner reverses later, the case still closes.
- **Retap** attempts with the same payer, merchant, and amount within two minutes are rejected.
- **Duplicate creation requests** with the same idempotency key return the original payment.

## Production path

| Area | Demo | Production |
|---|---|---|
| Storage | SQLite | PostgreSQL, partitioned audit table |
| Partner | SimulatedPSP | Real adapter behind the same three methods, plus webhooks |
| Events | Outbox table, drained on demand | Relay to Kafka or Redpanda |
| Locks | In-process RLock | Redis lock or row-level locking |
| Scheduling | Manual sweep endpoint | Worker or cron every 30 to 60 seconds |
| Audit anchoring | Head hash returned by API | Publish the head hash externally each day |
| Recommender | Rules | Model with explained reason codes, in shadow mode first |
| Auth | None | OIDC for merchants and ops, step-up for approvals |

## Known limits

- The recommender is rules-based. There is no ML model yet.
- No reconciliation against settlement files yet.
- No decline taxonomy (where in the chain a failure happened) yet.
- Complaint drafts are not withdrawn when a late reversal arrives.
- The simulator is in-memory, so partner state is lost on restart.
- Compensation is a calculation for display. It is not a payment, and the bank must credit it.

## Regulatory references

- RBI circular RBI/2019-20/67 (DPSS.CO.PD No.629/02.01.014/2019-20), 20 September 2019: TAT and compensation for failed transactions.
- RBI Integrated Ombudsman Scheme, 2021 (escalation route for unresolved complaints).

Figures are modelled from the circular and must be verified against the current text before any external use. This is not legal advice.

## Acknowledgements

The design draws on ideas from public projects. The code here is original.
- Saga parking for transfers that need reconciliation (ledger-py, no license file: ideas only).
- Ledger invariants and witness reconciliation (payment-engine, no license file: ideas only).
- Decline-location taxonomy and webhook-plus-polling (payhub, Apache 2.0).
- Chaos scenarios for stuck payments (carbon-layer, Apache 2.0).
- Settlement matching (settleflow, MIT).

## Modules added or changed in 2.5

- `pivaan/metrics.py`: pure Prometheus text rendering. `api.py` only calls `render(service.metrics())`. Exported names
  are listed in `EXPORTED_NAMES` and checked against `ops/alerts.yml` and RUNBOOK section 10 by `tests/test_observability.py`.
- `pivaan/audit.py`: every string in an audit payload is redacted before storage (see SAFETY.md). Verification still
  covers the stored payload, so the chain stays valid.

## Action gating (2.8)

`service.tick` builds a proposal from `decision.recommend`, then holds it with a WAIT if a reversal is in flight.
Only after that does `decision.evaluate` run its gates. `service.py` is still large. The next split is to move the
in-flight check and `_reversal_in_flight` into `decision.py` or a new `actions.py`, once the full gate is green.
