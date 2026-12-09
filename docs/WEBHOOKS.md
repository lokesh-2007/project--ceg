# Partner Webhooks

`POST /api/webhooks/partner` accepts signed status events from a payment partner.
Partners do not use API keys. Authentication is the HMAC signature alone.

## Request

Headers
- `X-Pivaan-Timestamp`: unix seconds when the partner sent the event
- `X-Pivaan-Signature`: hex HMAC-SHA256 of `"<timestamp>.<raw body>"` with the shared secret (`PIVAAN_WEBHOOK_SECRET`)

Body
```json
{"event_id": "evt_123", "type": "payment.status",
 "data": {"psp_ref": "SIM...", "status": "SUCCESS"}}
```
`status` is one of `SUCCESS`, `FAILED` (debited, not credited), `REVERSED`, `PENDING`.

## Responses

| Case | Status | Body |
|---|---|---|
| Applied | 200 | `{"applied": true, "case_id": ...}` |
| Repeat of an applied event | 200 | `{"duplicate": true}` |
| Unknown payment reference | 200 | `{"applied": false}` (recorded for review) |
| Bad or missing signature | 401 | rejected, nothing stored |
| Timestamp more than 5 minutes off | 401 | replay protection |
| Malformed body or unknown type | 422 | nothing stored |

## Rules the system enforces

1. **Signature first.** Nothing is parsed or stored before the signature checks out.
2. **Duplicates are harmless.** `event_id` is unique. Partner retries cannot apply an event twice.
3. **Final beats polling.** A terminal status (`SUCCESS`, `FAILED`, `REVERSED`) from a verified
   webhook overrides later "pending" poll answers. A late poll cannot undo a confirmed outcome.
4. **Events act immediately.** After an event is applied, its case is ticked. If the case is busy,
   the next sweep handles it.
5. **Every event is stored.** `webhook_events` keeps the event ID, reference, status, and result.

## Adapter contract for a real partner

A partner adapter translates the partner's own callback format into this one. It must:
- verify the partner's own signature before calling this endpoint,
- map partner statuses onto `SUCCESS`, `FAILED`, `REVERSED`, `PENDING`,
- pass the partner's unique event ID as `event_id`,
- refuse to forward anything it cannot map, rather than guessing.

Rotate `PIVAAN_WEBHOOK_SECRET` by deploying the new value to both sides in one window. During the window,
run the old and new secrets side by side if the partner supports it.

## Security checks (2.4)

Every event passes, in order: signature match (constant time), timestamp within 300 seconds of our clock
(replay window), schema and status validation, event_id deduplication, then the transition guard. Replayed
old events fail the timestamp check. A changed body or timestamp fails the signature. Tests:
`tests/test_security.py`.

## Reversals and webhooks (2.8)

A `REVERSED` event arriving while a reversal is in flight completes the case through the normal sync. A `FAILED` event
while a reversal is in flight does not trigger a new reversal request; the case waits for ops (RUNBOOK section 15).
