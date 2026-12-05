# 001 — Reconcile integer amounts against independent records

**Decision**  
Store amounts as integer minor units with an explicit currency. Compare internal payments, provider records, settlement lines and ledger observations using deterministic rules. Keep findings and exact per-currency exposure with each reconciliation run.

For a finalized settlement, the expected amount is gross capture minus processed refunds recorded by the settlement time. For an open settlement, the current net amount applies. The report uses the largest exposure per payment and currency when multiple discrepancies overlap. It leaves currencies in their original units.

**Trade-offs**  
Database aggregates, duplicate detection, and state transitions remain independently testable. This design requires explicit rules for each payment lifecycle case. An aggregate across currencies would require an exchange-rate source and a valuation timestamp. Overlapping per-payment estimates favor a conservative figure and can understate independent exposures that share one payment identifier.

**Implementation**  
See [reconciliation.py](../../backend/app/reconciliation.py), [financial schema](../../backend/migrations/001_financial_core.sql), and [finance tests](../../backend/tests/test_finance_core.py).
