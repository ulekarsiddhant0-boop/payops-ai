# 003 — Claim approvals and write financial effects in one transaction

**Decision**  
Use an application-level transaction boundary for simulated financial writes. SQLite uses an immediate write transaction. PostgreSQL uses a transaction-scoped advisory lock. The approval executor claims an approved row with a conditional update and uses a savepoint to contain domain errors. It writes the result and audit event in the same transaction as the effect.

Tenant keys scope lookups and constraints. Idempotency keys identify operation requests and provider events. Reuse with a different payload fails. Resetting synthetic records expires the merchant's outstanding approvals so reused demo identifiers require fresh investigation.

**Trade-offs**  
Coarse serialization is straightforward to reason about in a single-workspace demo and supports the same semantics across both databases. Independent merchants contend on the lock. A larger installation should measure that contention and may adopt merchant-scoped write locks. The live ledger check during an approved retry holds the short write lock for the duration of its bounded HTTP calls.

**Implementation**  
See [db.py](../../backend/app/db.py), [approvals.py](../../backend/app/approvals.py), and [finance.py](../../backend/app/finance.py).
