# Release history

## V2 — Adaptive investigations

V2 builds on the verified V1 baseline at `02f4060` and preserves the existing dashboard, financial and ledger boundaries, approval transaction, and public API. [V2 change set](https://github.com/ulekarsiddhant0-boop/payops-ai/commit/fd7de64f72b33459c030831f2d4ed7ad9f8ce0b2) · [V2 merge verification](VERIFICATION.md#github-actions)

- Replaced the fixed investigation sequence with a loop that reevaluates typed, merchant-scoped actions after each observation. It enforces time, step, provider, and duplicate-call limits, with deterministic fallback during provider failures.
- Added an evidence-linked decision timeline, hypotheses, supporting and contradictory evidence, fallback and termination information, and an evaluation and health workspace.
- Expanded verified Go journal coverage. Each merchant can link up to 24 eligible captures, and PayOps can recover a committed post whose response is lost by replaying the stable upstream key. Added concurrency, recovery, and provenance checks. [Ledger recovery decision](decisions/005-ledger-recovery.md)
- Added read-only shared previews with a fixed viewer identity and write protection, plus full-stack Compose build and smoke verification. [Shared preview and deployment](DEPLOYMENT.md)
- Retained the 61 regression cases and added 20 held-out cases and a fixed multi-source comparator. Recorded the slower V2 HTTP benchmark and retained the local and CI verification results. [Evaluation](VERIFICATION.md#investigation-evaluation) · [Benchmarks](VERIFICATION.md#performance-benchmarks)

## V1 — Operations and reconciliation workspace

- Introduced relational migrations, synthetic merchant data, payment and webhook simulation, deterministic reconciliation and anomaly rules, and the Go ledger HTTP adapter.
- Delivered the React operations workspace, bounded investigation tools, evidence-backed reports, role-scoped approvals, and audited simulated corrections. Added local and Compose startup, CI, and browser verification.
- Reused PostgreSQL connections through a bounded pool after timeouts during browser tests. Approval decision and execution now check expiry after acquiring the write lock. Added regression coverage of the expiry boundary.
- Preserved the original currency for unbalanced ledger observations and counted payment exposure once when the observation and payment currencies differed. Grouped dashboard queries and consolidated anomaly windows. [Financial reconciliation decision](decisions/001-financial-reconciliation.md)
- Recorded SQLite and PostgreSQL verification, the 61-case offline evaluation, and the early and final V1 benchmarks. The Linux runner exercised real Go journal traffic. [V1 verification evidence](VERIFICATION.md#github-actions)

The decision records describe the trade-offs behind the reconciliation, ledger, approval, anomaly detection, and recovery designs. [Architecture decision records](decisions/)
