# Delivery and verification

This page records the V1 publication checks. Follow the [V2 upgrade and verification](V2_UPGRADE_PLAN.md) for the adaptive investigation release.

PayOps AI implements the seeded settlement and failed-payment workflows inside this repository. The Windows review setup uses SQLite and a deterministic provider. PostgreSQL is implemented and exercised independently. The application uses synthetic data in both configurations.

## Implementation checklist

- [x] Inspect Windows tooling and upstream Ledger Engine source, migrations, tests, and API.
- [x] Set up project structure, database migrations, runtime configuration, local seed and readiness.
- [x] Implement financial simulation, payment events, reconciliation, anomaly rules and the Go HTTP adapter.
- [x] Implement bounded investigation, tool traces, approval execution and audit.
- [x] Implement the React operations workspace and browser tests.
- [x] Run backend and browser tests against SQLite and PostgreSQL, a 61-scenario offline evaluation, and a 10,000-payment benchmark.
- [x] Prepare local startup, Docker Compose, CI, demo and interview documentation.
- [x] Capture live screenshots of the overview, investigation, reconciliation, approval, and mobile light theme.
- [x] Run the native Go service and verify real journal traffic on the GitHub Actions Linux runner.
- [x] Verify the GitHub Actions results for the publication build.
- [ ] Evaluate hosted-model behavior with separately authorized provider credentials.

## Verification matrix

| Area | Result |
| --- | --- |
| Application startup and seed | Initialized SQLite and PostgreSQL, seeded both merchants, and exercised ready/health. A separate benchmark seeded 10,000 payments. |
| Deterministic finance | Payment transition, tenant isolation, exact impact, refund, idempotency and concurrent-writer tests exercised. |
| Investigation and correction | Verified real database reads, evidence references, analyst authorization, approver decisions, exact-once settlement retry, audit and reconciliation rerun. |
| Backend test run | 114 passed, 2 native Go integration tests skipped, 87% measured line coverage. PostgreSQL tests enabled. One earlier run hit an intermittent local PostgreSQL connection timeout. The final run passed using the disposable loopback database with `sslmode=disable`. |
| Frontend build and unit tests | Vite production build and TypeScript checks passed. Vitest passed 11 tests. |
| Browser workflows | All six Playwright tests passed on both SQLite and PostgreSQL. They covered settlement injection through approval, execution, audit and clean rerun, failed-payment investigation through rejection, merchant isolation, anomaly investigation, API error recovery, and mobile theme persistence. |
| GitHub Actions publication run | Both jobs passed. The backend ran 116 tests, including both live Go integration cases. Playwright passed all six scenarios on each database. [Publication verification run](https://github.com/ulekarsiddhant0-boop/payops-ai/actions/runs/47533415552) |
| Ledger integration | Pinned revision matched the public main ref. The Go server and migration commands built. Mocked HTTP contract tests and application recovery tests passed. All five upstream SQL migrations applied to a disposable PostgreSQL database. The database posted a balanced journal and rolled back an imbalanced journal. Windows Application Control blocked the compiled Go binaries from running. |
| Docker Compose | `docker compose config --quiet` passed. Desktop's Linux engine returned HTTP 500 and WSL reported disabled virtualization, so image builds and Compose startup are unverified on this host. |
| AI evaluation | 61 of 61 completed by the offline workflow. The one-record baseline identified 21 of 61. No unsupported claims or unauthorized executions occurred. See [methodology and limits](../evaluations/README.md). |

## Benchmark

This run used Windows 11 x64, Python 3.13.14, SQLite and FastAPI's in-process transport on an eight-logical-CPU host. It used one merchant and 10,000 synthetic payments. The investigation used the deterministic provider. All 143 measured operations returned successfully.

| Operation | Requests | Concurrency | Median | P95 |
| --- | ---: | ---: | ---: | ---: |
| Dashboard overview | 25 | 1 | 249.80 ms | 535.19 ms |
| Filtered payments | 80 | 8 | 81.86 ms | 124.77 ms |
| Full reconciliation | 12 | 1 | 1,446.44 ms | 3,140.01 ms |
| Payment investigation | 25 | 1 | 229.65 ms | 367.35 ms |
| Seed and initial reconciliation | 1 | 1 | 12,851.30 ms | 12,851.30 ms |

The reconciliation median corresponds to about 6,914 records per second. After replacing full dashboard record reads with grouped SQL queries and consolidating anomaly windows, the observed dashboard median fell from 467.66 ms to 249.80 ms. Both executions shared a development host, and some other timings rose between runs. The results describe these two runs and should not be used as capacity estimates.

[Current benchmark JSON](benchmark-results.json) · [Earlier benchmark JSON](benchmark-baseline.json)

## Final integration fixes

- PostgreSQL initially timed out while repeatedly opening connections during browser tests. The API now reuses a bounded connection pool. The complete PostgreSQL browser suite passed in 33.9 seconds after the change.
- Approval decisions and execution now take their expiry timestamp after obtaining the write lock. A regression test covers waiting past the expiry boundary for both operations.
- Reconciliation preserves the original currency of an unbalanced ledger observation and books the payment exposure once when that currency differs from the payment currency.

## Scope and operational boundaries

- The isolated reviewer deployment uses self-selected demo identities with signed, tenant-scoped sessions. Replace demo login before making the service available to a shared audience.
- The verified corrective actions are simulated settlement retry and flagging a payment. Refunds are part of the synthetic data and the deterministic domain tests.
- Reconciliation and investigations use synthetic ledger observations for the general seeded dataset. With a configured upstream service the seeded `PAY-1043` case can link a real Go journal. Upstream unavailability is explicit and approval execution rechecks ledger evidence.
- Hosted OpenAI and Gemini adapters have mocked contract coverage. The live provider performance and API cost remain unmeasured.
- Statistical detector performance comes from seeded patterns and isolated windows. Real merchant thresholds require independent calibration.

## Review and publication checklist

1. Rehearse `PAY-1043` and `PAY-1042` using the demo script and explain the evidence and approval checks.
2. Read the architecture and interview guides. Run the exercises for a reconciliation rule, stale decision, and webhook replay.
3. Review the Go-enabled test results and rerun the Docker Compose deployment checks on a compatible host.
4. Review the upstream licensing status before redistributing a built ledger image. The integration fetches the upstream source separately.
5. Confirm local environment files, database files, runtimes and dependencies remain ignored. Use a public-safe author identity when committing.
6. Review the GitHub Actions results before adding a status badge.
