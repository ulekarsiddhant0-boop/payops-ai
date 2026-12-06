# Architecture and financial invariants

See the [system diagram and phased checks](IMPLEMENTATION_PLAN.md). The browser uses the same-origin HTTP API. FastAPI validates the session and scopes every view to its merchant. The finance service handles payment state, refunds, webhook deduplication, settlement simulation, reconciliation and statistics. Investigation and approval records use the same application database as finance, so execution and audit can commit together.

```mermaid
sequenceDiagram
    actor Analyst
    participant API
    participant Finance
    participant Workflow
    participant Ledger as Go Ledger Engine
    actor Approver
    Analyst->>API: Run reconciliation for PAY-1043
    API->>Finance: Snapshot and compare payment sources
    Finance->>Ledger: Read transfer and account history
    Finance-->>Analyst: Delayed settlement discrepancy
    Analyst->>API: Investigate payment
    API->>Workflow: Bound tools to the merchant and objective
    Workflow->>Finance: Read payment, settlement, ledger and run evidence
    Workflow-->>Analyst: Evidence-linked report and pending proposal
    Approver->>API: Approve proposal
    Approver->>API: Execute approved proposal
    API->>Finance: Revalidate and settle atomically with audit
    Approver->>API: Run reconciliation again
    API-->>Approver: Scoped comparison and updated result
```

## Transaction integrity

- All money columns use integer minor units. Financial exposure is grouped by currency. Dates are UTC, and reconciliation uses explicitly bounded filters when supplied.
- A payment is addressed by both merchant and payment ID. Two tenants may use the same visible payment ID. A matching or authorization check always includes its merchant.
- Webhook receipts combine merchant and provider-event identifier. Duplicate deliveries produce a consistent result without applying the state transition again. Terminal financial states and out-of-order events follow explicit transition rules.
- An approval claims an eligible row and applies a correction in one database transaction. A savepoint allows the failed approval result and its audit entry to commit after rolling back an invalid action. Rejected, stale, expired and already executed requests cannot reapply a financial mutation.
- A reconciliation run stores a historical snapshot. Recompute after a correction to see the new outcome. Sum the currency impact field within each currency rather than across currencies.

## Ledger Engine

PayOps integrates with the Go and PostgreSQL [Ledger Engine](https://github.com/ulekarsiddhant0-boop/ledger-engine/tree/50e0c969d4895148a01600df1aa423a85de77572) at revision `50e0c969d4895148a01600df1aa423a85de77572`. No original files are copied into this repository. The upstream checkout did not contain a license file when inspected. Review distribution rights before publishing an image that incorporates upstream binaries.

The pinned checkout implements positive signed 64-bit amounts, account kinds and normal sides, idempotent writes, locking strategies, immutable posted entries, balanced posting constraints, audit-chain verification and an outbox. PayOps reuses the default row-lock service path and HTTP contracts, independent of the outbox and benchmark strategies.

| Upstream route | PayOps purpose |
| --- | --- |
| `GET /ready` | Verify the configured service can access its database |
| `POST /accounts` | Provision dedicated synthetic clearing and merchant accounts for the demo proof |
| `POST /deposits` | Post the known synthetic capture with a stable idempotency key |
| `GET /transfers/{id}` | Read the posted transfer state and journal reference |
| `GET /accounts/{id}/transactions?limit=20` | Read actual debit and credit rows and tally their minor units |

The integration links up to 24 eligible captures per merchant when provisioning is configured. It prioritizes `PAY-1043`. Other seeded journal records are labeled synthetic fixtures. A network outage and an upstream 404 are separate outcomes. Live reads, cached identity, and availability carry their own provenance. The application accesses the upstream database through the service API.

The adapter accepts a dedicated base URL. Its authorization tokens stay server-side. Upstream credentials come in separate read and provisioning roles. PayOps persists each intent before posting. The stable upstream key lets recovery replay a request after either service loses a response. PayOps commits the verified attachment and audit event together. Changing the seed may leave historical proof postings in the dedicated upstream database. [Ledger recovery decision](decisions/005-ledger-recovery.md)

## Investigation and execution

The bounded workflow classifies the objective and reevaluates allowed actions after each observation. Decisions use typed, merchant-scoped tools and respect step, elapsed-time, duplicate-call, and provider budgets. Optional model providers receive a minimized projection of evidence and can select from validated choices. A deterministic fallback can continue when a provider fails. The public trace records decisions, supporting and contradictory evidence, tool failures, and the termination reason.

The API provides synchronous investigations and a streaming endpoint. Live tool updates expose only public progression and tool events. Report state, approval state and completion details persist even when a reviewer leaves the browser page.

Approvers separately decide and execute. The supported operations are simulated settlement retry and review flagging. The system rechecks target state and the saved impact before applying a retry. Simulation Lab controls are admin-only. They are an explicit demonstration mechanism for injecting synthetic events and replacing a tenant dataset.

PostgreSQL uses a bounded pool of two to six reusable connections. The application waits for the pool before starting. Read requests use repeatable-read snapshots, writes preserve their transaction-level lock, and exhausted checkout capacity produces a retryable 503 response. The application returns connections to the pool at transaction exit and closes the pool on shutdown. [Psycopg connection pool API](https://www.psycopg.org/psycopg3/docs/api/pool.html)

## Decisions

| Decision | Reason and trade-off |
| --- | --- |
| Integer minor units | Exact comparison and aggregation. Currency conversion is outside this release. |
| Deterministic reconciliation and action validation | Reproducible finance facts and stable safety rules. New checks are added as code and tests. |
| Reuse the Go service over HTTP | Preserve posting invariants and avoid coupling to upstream database internals. Cross-system consistency uses replay. |
| Bounded Python workflow | A small workflow provides typed, observable stages and failure handling without additional orchestration infrastructure. |
| Interpretable anomaly thresholds | Operators can inspect the observed rate, baseline, and threshold before acting. Synthetic seed patterns limit calibration. |
| PostgreSQL plus SQLite demo | Deployment supports PostgreSQL. SQLite lowers review setup cost but serializes writers and provides different performance characteristics. |
| Signed demo sessions | Local reviewers can try role separation without credentials. A shared synthetic preview uses a fixed Meridian viewer whose API requests are read-only. Non-synthetic access requires authenticated workspace membership. |
