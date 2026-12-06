# PayOps AI V2 upgrade

The upgrade starts from commit `02f4060`. Keep the existing dashboard, financial ledger boundaries, approval transaction, and public API compatible. Replace the fixed investigation phases with a bounded loop that re-evaluates the next action after each observation.

## Verified baseline

| Check | Result before editing |
| --- | --- |
| Local backend | 114 passed, two live Go tests skipped, 87% line coverage |
| Local frontend | 11 tests passed and the TypeScript/Vite production bundle built |
| GitHub verification of the same baseline | Both jobs passed on `02f4060`. The backend passed 116 tests, including live Go. The browser suite passed six scenarios on each database. [Baseline workflow](https://github.com/ulekarsiddhant0-boop/payops-ai/actions/runs/47533614161) |
| Evaluation | V1 artifact reports 61 of 61 and a 21 of 61 single-record baseline. |
| Performance | Latest V1 benchmark measured 10,000 fixture payments on SQLite and in-process HTTP. Reconciliation took 1,446.44 ms median and 3,140.01 ms P95. |
| Docker | Compose CLI available. Local engine access remains blocked. |

## Work and acceptance checks

- [x] Inspect baseline history, test suites, architecture, deployment, benchmarks, and upstream API contracts.
- [x] Route typed, merchant-scoped decisions from current observations and enforce time, tool, provider, and duplicate limits.
- [x] Persist and display public decisions, hypotheses, supporting and contradictory evidence, fallback, and termination.
- [x] Preserve the 61 regression scenarios and measure adaptive paths against single-record and multi-source comparators on fresh fixtures.
- [x] Expand the eligible Go proof selection to 24 captures per merchant and add lost-response, concurrency, and provenance checks.
- [x] Prevent public visitors from changing shared records, switching identities, or starting model calls.
- [x] Add a full-stack Compose verification workflow and a reviewer setup guide.
- [x] Run regression, browser, evaluation, and performance checks and record their actual results.

The default verification uses the offline provider and synthetic data. Hosted model calls, public deployments, upstream redistribution, and pushing the V2 branch require owner authorization.

## Local verification

| Check | V2 result |
| --- | --- |
| Backend | 138 passed on SQLite and PostgreSQL 17.12 with 88% line coverage. The full run skipped three tests that require a native Go ledger. Ruff and `git diff --check` passed. |
| Frontend | The TypeScript check and production build passed. All 17 component tests passed. Playwright passed all seven scenarios on SQLite and all seven on PostgreSQL, including decision evidence links and system health. The Windows build and component tests used Vite's native config loader. |
| Existing database | A copy of the V1 SQLite workspace migrated and preserved 640 payments, two historical investigations, and two approvals. |
| Public access | All eight API tests passed, including fixed viewer identity, write protection, read-only approval expiry, request body limits, and shared investigation throttling. |
| Loopback smoke test | The built frontend, recorded evaluation report, scoped delayed settlement, decision trace, approval, execution, audit, and clean reconciliation all passed against Uvicorn and the offline ledger. |
| Go ledger | Both commands compiled from the pinned upstream revision. Windows Application Control blocked the migration executable. The three native tests are part of the backend CI job. PostgreSQL and simulated HTTP failures covered concurrent recovery and the lost-response path locally. [Live test setup](DEPLOYMENT.md#verify-the-go-integration-on-a-compatible-host) |
| Evaluation | All 61 regression cases and 20 held-out cases passed with zero unsupported claims or unauthorized tool actions. The adaptive and fixed multi-source workflows both scored 81/81 for root cause. The single-record baseline scored 26/81. The adaptive workflow averaged 3.26 calls against 6.35 for the fixed comparator, with median times of 36.24 ms and 10.16 ms respectively. [V2 evaluation report](../evaluations/v2-results.json) |
| 10,000-payment benchmark | All 143 measured operations passed. Reconciliation median/P95 was 10.22 s/16.49 s and investigation median/P95 was 1.13 s/1.75 s. Reconciliation was slower than the historical V1 result during this run alongside other local checks. [Benchmark JSON](benchmark-v2.json) |
| Compose | `docker compose config --quiet` passed. The Docker Engine was unavailable on the Windows host. The `compose` CI job runs the image build and the real-stack smoke test. [Reviewer setup](DEPLOYMENT.md#compose-with-go-ledger-engine-and-postgresql) |

A three-sample diagnostic measured the finance reconciliation call directly against an in-memory SQLite database with 10,000 payments per revision. The median was 1.99 s on V1 and 1.39 s on V2. The recorded HTTP benchmark measures the full request path with a file-backed database.
