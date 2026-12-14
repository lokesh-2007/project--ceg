# Pi Vaani: Product Plan

## 1. The problem in one line

When a digital payment debits a customer but never credits the payee, nobody
owns the fix end to end. The bank, the app, the merchant, and the customer each
see part of the story, and the customer's only tool is to pay again.

## 2. Who buys it (the most important decision)

Pi Vaani is an operations and compliance product. Its buyer is the party that
must resolve stuck payments within the RBI timeline and answer for failures.

| Buyer | Pain | Fit | Verdict |
|---|---|---|---|
| Payment aggregators and PSPs | Reversal SLAs, complaint volume, audit demands | Strong: they hold the partner relationship and the regulatory exposure | **Primary** |
| Merchant acquirers and banks | Failed-transaction complaints and ombudsman cases | Strong, but long sales cycles | Secondary |
| Merchants (SMBs) | Lost sales and confused customers | Real but weak buying power; they cannot trigger reversals themselves | Distribution channel, not the payer |

Sell to PSPs and acquirers as an operations layer. Give merchants a free
read-only view and a status page so they help drive adoption without becoming
the paying customer.

## 3. Product scope by stage

**Stage 1: Pilot (one partner, read-mostly).** Detect, track deadlines, draft
complaints, ops console, audit export. Reversals are executed by the partner
on instruction. Success metric: percentage of failed transactions with a
visible deadline and a complaint ready within one hour.

**Stage 2: Production (one partner, automated).** Live partner adapter with
webhooks plus status polling, reconciliation against settlement files, role-based
access for ops and merchants, SLA dashboards, and alerts.

**Stage 3: Platform.** Multiple partner adapters, a model-based recommender with
explanations, shadow-mode policy testing, and an API for partner integration.

## 4. What the code already covers

| Capability | Status |
|---|---|
| Case state machine with explicit transitions | Built and tested |
| RBI reversal windows and compensation maths | Built and tested (figures to be verified against current text) |
| Decision gates with reasons and versioned policy | Built and tested |
| Retap guard, idempotent actions, payer velocity check | Built and tested |
| Complaint drafts | Built (template, needs legal review) |
| Hash-chained audit log | Built and tested; external anchoring not yet automated |
| API keys with merchant and ops roles, tenant isolation | Built and tested |
| Background sweeper | Built |
| PostgreSQL support with versioned migrations | Built; tested against PostgreSQL 16 (embedded) on every test, plus a production-mode startup |
| Production configuration checks | Built; refuses unsafe settings at startup |
| Structured JSON logs and request IDs | Built |
| Readiness endpoint | Built |
| Settlement reconciliation (CSV import, mismatch report, audit) | Built; file format is our own, not a partner's |
| Partner resilience: classified errors, jittered retries, circuit breaker | Built and tested; breaker state is per process |
| Multi-replica sweeping with leases and `SKIP LOCKED` | Built; tested with four processes on PostgreSQL |
| Kill switch, merchant daily cap, invariant checks | Built and tested; see `docs/SAFETY.md` |
| Shared circuit breaker in the database | Built and tested across replicas |
| Intent-then-confirm payment creation with idempotent partner create | Built and tested, including recovery after timeouts |
| Two-person resume of automation | Built and tested; live-checked on PostgreSQL |
| Fail-closed production startup without a partner adapter | Built and tested |
| Operations runbook | `docs/RUNBOOK.md` |
| Signed webhook intake with replay protection and deduplication | Built and tested; contract in `docs/WEBHOOKS.md` |
| Prometheus metrics | Built and tested |
| Failure scenario runner (8 scenarios) | Built; all pass |
| Idempotency fingerprints (reused keys refused) | Built and tested |
| Compensation ledger (owed, then credited with a reference) | Built and tested |
| Complaint withdrawal when the reversal lands | Built and tested |
| Reconciliation findings workflow | Built and tested |
| Ops void for unconfirmed intents, with evidence | Built and tested |
| Retention redaction | Built and tested; period needs legal sign-off |
| API rate limiting (shared across replicas) | Built and tested |
| Keyset pagination for case lists | Built and tested |
| Body size limits, security headers, safe error responses | Built and tested |
| Operations console (`/ops`) | Built; tested for serving and policy compliance; not browser-tested |
| Merchant console (`/merchant`) | Built; merchant view filtered server-side and tested |
| Alert rules as code | Built; cross-checked against exported metrics |
| Preflight script | Built; read-only; refuses without partner, legal sign-off, retention |
| Migration recovery procedures | Written; restore-based, no automatic downgrade |
| Customer messages (plain language, outcome-aware) | Built; English only, needs native-speaker review for other languages |
| Dockerfile, compose (app + PostgreSQL), CI pipeline | Built; Docker build and staging deploy not run in this environment |
| Dashboard | Built (single page, demo quality) |

## 4a. What the latest stage did and did not do

Done: database migration to PostgreSQL (verified on PostgreSQL 16), production
configuration checks, structured logs, readiness, settlement reconciliation.

Not done, and why: a real partner adapter and webhook intake (needs a partner
sandbox and credentials), a staging deployment (needs infrastructure and access
I don't have here), and multi-replica sweeping (needs a lease or queue design).
These are the gating items for Stage 2.

## 4b. Remaining work that cannot be done from the code alone

Partner adapter (needs a partner's sandbox and credentials), signed webhook intake,
legal review, a live staging deployment, and penetration testing. Everything else in
Stage 1 and 2 is implemented and tested.

## 5. What it still needs before real customers

These are not engineering tasks I can finish alone. Each needs an owner.

| Requirement | Why | Owner |
|---|---|---|
| A live partner integration (PSP sandbox, then production) | The simulator cannot prove anything about real money | Engineering with partner |
| Legal review of the business model and the regulatory position | Confirm Pi Vaani is an instruction and tracking layer, not a payment service requiring authorisation, and check the partner's obligations | Counsel |
| Verified regulatory figures | Timelines and compensation must come from the current RBI text, and the NPCI and RBI sources must be reconciled | Compliance |
| Data protection compliance (India's DPDP Act, 2023) | The system stores payer identifiers and payment data | Compliance and engineering |
| Security review and penetration test | Auth, tenant isolation, webhook verification, and key handling need independent testing | External firm |
| PostgreSQL, secrets management, TLS, backups | SQLite and a single process are fine for demos, not for production | Engineering |
| Observability: logs, metrics, alerts, on-call | Operations teams need to know when a case breaches its deadline | Engineering |
| Support and complaint workflow | Customers and merchants will need humans for edge cases | Operations |

## 6. Business model (hypotheses to test)

- **Per resolved case** pricing, for example a fee per case that reaches a terminal state.
- **Platform fee** per partner per month, with volume tiers.
- **Compliance pack** with audit exports and SLA reports sold as an add-on.

Test these with two or three PSP conversations before building pricing features.

## 7. Risks

| Risk | Mitigation |
|---|---|
| The partner won't share status or reversal APIs | Pilot with a partner who already has a sandbox; keep the adapter narrow |
| Regulators treat the product as a payment service | Keep it an instruction and tracking layer; get written counsel opinion early |
| Automated reversals cause loss if the status is wrong | Gates require a final partner status; approvals for high-value or risky cases |
| Complaint drafts give wrong legal advice | Templates reviewed by counsel; drafts clearly marked for the customer to send |
| Competitors or the partner build it in-house | Compete on the audit trail, SLA tooling, and multi-partner view |

## 8. Next 90 days (proposed)

1. **Weeks 1–3:** PostgreSQL migration, secrets from environment, structured JSON logs, and a deploy to a staging environment.
2. **Weeks 3–6:** Partner sandbox adapter with signed webhooks and status polling. Settlement file import and reconciliation.
3. **Weeks 6–9:** Ops console improvements, SLA breach alerts, audit export, and the first security review.
4. **Weeks 9–12:** Pilot with one partner on real non-production traffic, with a weekly review of decisions and overrides.

## 9. Decisions needed from you

- Which partner or partner type you want to approach first.
- Whether you want to pursue this as a company, a hackathon project, or research.
- Budget for legal review and a security audit. Both are required before real customers.
