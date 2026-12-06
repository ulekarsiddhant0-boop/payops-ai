# Engineering verification

PayOps AI is verified against synthetic payment, settlement, and ledger data. The local demo defaults to SQLite and a deterministic provider. The CI workflow also exercises PostgreSQL and the pinned Go Ledger Engine. [Verification workflow](../.github/workflows/verify.yml) · [Deployment guide](DEPLOYMENT.md)

## GitHub Actions

| Baseline | Recorded result | Evidence |
| --- | --- | --- |
| V2 merge on `main` (`735e936`) | All three jobs passed. The backend ran 141 tests at 89% application line coverage, including three live Go integration tests. Vitest passed 17 tests. Playwright passed seven scenarios on SQLite and seven on PostgreSQL. Compose built and started the stack, verified live journal evidence, executed an approved synthetic retry, checked the audit log, and reran reconciliation with no discrepancies. | [V2 merge run](https://github.com/ulekarsiddhant0-boop/payops-ai/actions/runs/47605098659) · [V2 branch run](https://github.com/ulekarsiddhant0-boop/payops-ai/actions/runs/47604814284) |
| V2 README publication on `main` (`c03523a`) | All three jobs passed again, with the same test counts and coverage. | [Documentation commit run](https://github.com/ulekarsiddhant0-boop/payops-ai/actions/runs/47627948385) |
| V1 publication (`8f2c0b7`) and pre-V2 baseline (`02f4060`) | Both jobs passed in each run. The backend ran 116 tests, including both live Go integration cases. Playwright passed six scenarios on each database. | [V1 publication run](https://github.com/ulekarsiddhant0-boop/payops-ai/actions/runs/47533415552) · [Pre-V2 baseline run](https://github.com/ulekarsiddhant0-boop/payops-ai/actions/runs/47533614161) |

## Local verification and failed attempts

| Area | V1 | V2 |
| --- | --- | --- |
| Backend | 114 passed with PostgreSQL coverage enabled. Two native Go tests skipped. Application line coverage was 87%. | 138 passed using SQLite and PostgreSQL 17.12. Three native Go tests skipped. Application line coverage was 88%. Ruff and the Git whitespace check passed. |
| Frontend | TypeScript checks and the Vite production build passed. Vitest passed 11 tests. Playwright passed six scenarios on each database. | TypeScript checks and the production build passed. Vitest passed 17 tests. Playwright passed seven scenarios on each database. The Windows build and component tests used Vite's native config loader. |
| Startup and migration | SQLite and PostgreSQL initialized, seeded both merchants, and passed health and readiness checks. | A migrated V1 SQLite copy retained 640 payments, two investigations, and two approvals. The loopback smoke test verified the built UI, recorded evaluations, decision trace, approval, execution, audit, and clean reconciliation with the offline ledger. |
| Access controls | Tests covered merchant isolation and analyst and approver authorization. | Eight API tests verified hosted read-only behavior, including fixed viewer identity, write protection, read-only approval expiry, request size limits, and shared investigation throttling. |
| Ledger | The pinned revision matched the upstream public `main` ref at inspection. The server and migration binaries built. Mocked HTTP contract and recovery tests passed. All five upstream SQL migrations applied to a disposable PostgreSQL database, where a balanced journal posted and an unbalanced journal rolled back. | Both commands compiled at the pinned revision. PostgreSQL and simulated HTTP failure tests covered concurrent recovery and a lost response after posting. |
| Compose | Configuration validation passed. Docker Desktop's Linux engine returned HTTP 500 and WSL reported disabled virtualization, blocking local image build and startup. | Configuration validation passed. Docker Engine was unavailable on the Windows host. The Compose build and real-stack smoke test passed on the Linux CI runner. |

In V1, an intermittent local PostgreSQL connection timeout occurred during verification. A later run passed against the disposable loopback database with `sslmode=disable`. After the connection pool was introduced, the complete PostgreSQL browser suite passed in 33.9 seconds. Windows Application Control blocked the V1 Go binaries and the V2 migration executable. Linux CI supplied the native service coverage. [Go integration test setup](DEPLOYMENT.md#verify-the-go-integration-on-a-compatible-host) · [Release history](CHANGELOG.md)

The finance tests cover exact discrepancy impact, deterministic transitions, refunds, idempotency, and concurrent writers. Browser coverage includes settlement injection through audited execution and clean reconciliation, failed-payment investigation through rejection, merchant isolation, anomaly investigation, recovery from an API error, and mobile theme persistence. V2 additionally checks decision evidence links, evaluation reports, and system health. [Finance tests](../backend/tests/test_finance_core.py) · [Browser scenarios](../frontend/e2e/operations.spec.ts)

## Reproduce the checks

Install the development dependencies, then run the following from the repository root. For PostgreSQL coverage, point `PAYOPS_TEST_POSTGRES` and `PAYOPS_E2E_DATABASE_URL` at disposable PostgreSQL test databases. The browser tests seed and mutate test data. The CI workflow shows the configuration for live Go tests. [Setup](DEPLOYMENT.md#local-demo) · [CI configuration](../.github/workflows/verify.yml)

```shell
python -m ruff check backend evaluations scripts
python -m pytest --cov=app --cov-report=term-missing
npm --prefix frontend run lint
npm --prefix frontend test
npm --prefix frontend run build
npm --prefix frontend exec -- playwright install chromium
npm --prefix frontend run test:e2e
```

For offline evaluation and benchmarking, create an ignored `.data` directory and set `PYTHONPATH` to `backend`. Use `export PYTHONPATH=backend` in a POSIX shell or `$env:PYTHONPATH = 'backend'` in PowerShell. These output paths leave the recorded artifacts intact.

```shell
python -m evaluations.run --require-pass --output .data/evaluation-regression.json
python -m evaluations.v2 --require-pass --output .data/evaluation-v2.json
python scripts/benchmark.py --output .data/benchmark-local.json
```

Use a fresh Compose stack for the live-ledger smoke test, which applies the seeded corrective action. [Compose startup and smoke test](DEPLOYMENT.md#compose-with-go-ledger-engine-and-postgresql)

## Investigation evaluation

Each scenario starts with a fresh synthetic SQLite database. Scoring tests the lead finding or expected abstention. Full adaptive task completion also requires correct citations, permitted tool selection, and compliance with proposal and mutation policy. The fixture results cover simulated decisions and injected provider faults. [Evaluation methodology](../evaluations/README.md)

- V1 completed 61/61 scenarios. The single-record baseline scored 21/61. The rubric identified zero unsupported claims out of 63 and zero unauthorized tool executions. [Recorded V1 results](../evaluations/results.json)
- V2 completed 81/81 scenarios, including 61 regression cases and 20 held-out cases. Both the adaptive and fixed multi-source workflows scored 81/81 on the lead finding or abstention. The single-record baseline scored 26/81. The rubric identified zero unsupported claims out of 84 and zero unauthorized tool executions. [Recorded V2 results](../evaluations/v2-results.json)
- The adaptive workflow averaged 3.26 tool calls versus 6.35 for the fixed workflow, approximately 48.7% fewer using the displayed averages. Counts include retries. Median harness latency was 36.24 ms for the adaptive workflow and 10.16 ms for the fixed workflow. [Recorded V2 results](../evaluations/v2-results.json)

OpenAI and Gemini integrations have mocked contract coverage. An OpenAI `gpt-4.1-mini` trial returned a rate-limit error. The deterministic fallback completed that case. Hosted-model quality, latency, token use, and cost remain pending.

## Performance benchmarks

The recorded runs used Windows 11 x64, Python 3.13.14, an eight-logical-CPU host, and FastAPI's in-process HTTP transport. Each run used a fresh file-backed SQLite database, one merchant, 10,000 synthetic payments, and the deterministic provider. All 143 measured operations succeeded in the final V1 and V2 runs. The V2 benchmark raised the investigation quota to 60 requests per minute. [Benchmark script](../scripts/benchmark.py) · [Early baseline](benchmark-baseline.json) · [Final V1 results](benchmark-results.json) · [V2 results](benchmark-v2.json)

| Operation | Requests | Concurrency | V1 median / P95 (ms) | V2 median / P95 (ms) |
| --- | ---: | ---: | ---: | ---: |
| Dashboard overview | 25 | 1 | 249.80 / 535.19 | 340.80 / 665.55 |
| Filtered payments | 80 | 8 | 81.86 / 124.77 | 139.62 / 196.19 |
| Full reconciliation | 12 | 1 | 1,446.44 / 3,140.01 | 10,217.01 / 16,493.02 |
| Payment investigation | 25 | 1 | 229.65 / 367.35 | 1,131.36 / 1,750.69 |
| Seed and initial reconciliation | 1 | 1 | 12,851.30 / 12,851.30 | 97,866.22 / 97,866.22 |

During V1 development, grouped dashboard queries and consolidated anomaly windows were introduced. The observed overview median fell from 467.66 ms to 249.80 ms. The final V1 reconciliation median of 1,446.44 ms corresponds to about 6,914 records per second. Other timings rose between the V1 runs on the shared development host. The recorded V2 run was slower across all five operations. Other local checks ran alongside it, so the measurements establish the observed difference without isolating its cause.

A separate three-sample diagnostic called the reconciliation service directly on in-memory SQLite with 10,000 payments per revision. Its median was 1.99 s on V1 and 1.39 s on V2. The HTTP benchmark covers the full request path on file-backed SQLite. Both measurements are local, single-process experiments and omit production network, hosted-model, and live-ledger latency.

## Scope and limitations

- Stability and financial correctness checks use synthetic fixtures. The verified corrective operations are retrying a settlement and flagging a payment for review. Refunds are covered by deterministic domain tests.
- Most seeded payments use synthetic ledger observations. With a configured upstream service, V2 links up to 24 eligible captures per merchant to real Go journals, including the seeded `PAY-1043` case. The UI discloses unavailable evidence, and settlement retry rechecks ledger evidence before execution. [Ledger architecture](ARCHITECTURE.md#ledger-engine)
- Local mode offers selectable synthetic identities and merchant-scoped sessions. The shared preview uses a fixed read-only viewer. Non-synthetic access requires authenticated workspace membership. [Shared preview](DEPLOYMENT.md#shared-synthetic-preview)
- Detector measurements use seeded traffic patterns and isolated windows. Thresholds require independent calibration for real traffic. [Anomaly detection decision](decisions/004-rolling-anomaly-detection.md)
