# 002 — Keep the Go Ledger Engine behind its HTTP contract

**Decision**  
Use the upstream service's accounts, deposits, transfer lookup, and account transaction history. Provision a bounded synthetic proof for payment `PAY-1043` in each merchant workspace. Derive the idempotency key from the tenant, payment, amount, and currency. Verify the resulting journal by reading both account histories. Keep other seeded observations labeled as simulated.

A configured but unlinked demo payment yields an explicit unlinked observation. An outage on an existing linked payment yields unavailable evidence. The settlement executor rechecks the provider payment, settlement lines and current ledger proof before writing.

**Trade-offs**  
HTTP preserves the upstream project's ownership of accounting and its storage invariants. It introduces availability and response-time dependencies during proof verification. The bounded synthetic proof demonstrates the integration with a small, inspectable footprint. The adapter exposes the scope of coverage so operators can distinguish it from the volume of simulated activity.

**Implementation**  
See [ledger.py](../../backend/app/ledger.py) and [finance.py](../../backend/app/finance.py).
