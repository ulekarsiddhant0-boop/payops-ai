# PayOps AI implementation plan

PayOps AI is a synthetic payments operations workspace. A reviewer should be able to follow a settlement discrepancy from detection through evidence review, approval, execution, and a clean rerun.

## Architecture

```mermaid
flowchart LR
    UI[React operations workspace] --> API[FastAPI and demo session]
    API --> Finance[Payment simulation and reconciliation]
    API --> Cases[Investigation workflow]
    Cases --> Finance
    Cases --> Provider[Simulated provider or configured model]
    Cases --> Proposals[Approval proposals]
    API --> Proposals
    Proposals --> Finance
    Finance --> DB[(PayOps database)]
    Finance --> Adapter[Ledger HTTP adapter]
    Adapter --> Ledger[Go Ledger Engine]
    Ledger --> LDB[(Ledger database)]
```

PostgreSQL is the service deployment database. SQLite supports local demos, tests, and evaluation. PayOps owns merchant scoping, transaction simulation, discrepancy rules, and all approval decisions. The separately operated ledger is authoritative for its own synthetic postings. The offline mode labels synthetic ledger observations by source.

## Phases and exit checks

| Phase | Deliverable | Exit check |
| --- | --- | --- |
| Foundation | Local repository, schemas, demo boot | Migrate fresh databases and run health checks |
| Financial core | Seed, webhook state machine, reconciliation and Ledger Engine client | Run deterministic edge cases, verify authentic ledger postings and replay |
| Investigation | Bounded tools, provider abstraction, reports and trace | Verify citations against retrieved evidence and handle unavailable evidence |
| Operations | Anomaly rules, approvals and audit | Deny wrong roles, revalidate stale actions, and execute once under concurrency |
| Product | Responsive operations workspace and seeded reviewer flow | Exercise the same-origin UI against the API |
| Verification | Automated suites, evaluation, benchmark | Record commands, environment, and measured results |
| Delivery | Reproducible startup, CI, documentation and screenshots | Verify clean boot and list acceptance gaps |

## Risk and dependencies

- Ledger Engine is pinned to `50e0c969d4895148a01600df1aa423a85de77572`. It is an independently obtained dependency with its own migrations and PostgreSQL privileges.
- Payment states, amounts, and resolution preconditions come from deterministic code. External model output is advisory and must reference persisted read-only evidence.
- Local demo roles are intentionally selectable by reviewers. They demonstrate backend role separation inside a synthetic system and require operator identity integration before any shared production-style deployment.
- A portable local toolchain may be needed when Docker Desktop is unavailable. Package downloads, container builds, and optional model verification depend on network access.
- Scope the first release around the settlement and gateway incident journeys. Prefer explicit limits and measured verification for additional scenarios.
