# PayOps AI

**Agentic Payment Operations & Reconciliation Platform**

When payment, provider, settlement, and ledger records disagree, operations teams need to establish what happened before taking corrective action. PayOps AI detects discrepancies with deterministic rules, investigates them using merchant-scoped evidence, and routes simulated corrections through human approval and an audit trail.

[![Verify PayOps AI](https://github.com/ulekarsiddhant0-boop/payops-ai/actions/workflows/verify.yml/badge.svg)](https://github.com/ulekarsiddhant0-boop/payops-ai/actions/workflows/verify.yml)
[![Backend: FastAPI](https://img.shields.io/badge/backend-FastAPI-009688)](backend/requirements.txt)
[![Frontend: React](https://img.shields.io/badge/frontend-React-149ECA)](frontend/package.json)
[![Go Ledger Engine](https://img.shields.io/badge/ledger-Go%20Ledger%20Engine-00ADD8)](services/ledger/Dockerfile)
[![Database: PostgreSQL](https://img.shields.io/badge/database-PostgreSQL-4169E1)](docker-compose.yml)

[Quick start](#quick-start) · [Reviewer walkthrough](#reviewer-walkthrough) · [Architecture](#system-architecture) · [Documentation](#documentation)

![PayOps AI operations dashboard with the PayOps AI wordmark, payment trends, settlement health, and the operations queue](docs/screenshots/overview.png)

## Engineering highlights

| V2 verification | Result |
| --- | --- |
| GitHub Actions | **3/3 jobs passed** on `main` after the V2 merge (`735e936`) |
| Backend | **141 tests passed**, with **89% app line coverage** and live Go Ledger Engine integration tests |
| Frontend | **17 tests passed** in Vitest and **7 Playwright scenarios passed on each database**, SQLite and PostgreSQL |
| Docker Compose | Built and started a healthy PostgreSQL, Go Ledger Engine, and PayOps stack. The smoke test verified live journal evidence, human approval, simulated execution, audit, and a clean reconciliation rerun. |

[Verified V2 GitHub Actions run](https://github.com/ulekarsiddhant0-boop/payops-ai/actions/runs/47605098659)

### AI evaluation

The adaptive workflow completed **81/81 controlled offline scenarios** with **zero unsupported claims** across 84 rubric-scored claims and **zero unauthorized tool executions**. Each case starts from a fresh synthetic SQLite fixture. The suite includes 61 regression cases and 20 held-out cases, with simulated provider decisions and injected faults.

| Workflow | Correct lead finding or abstention | Average recorded tool calls |
| --- | ---: | ---: |
| Single-record baseline | 26 / 81 | — |
| Fixed multi-source workflow | 81 / 81 | 6.35 |
| Adaptive investigation workflow | **81 / 81** | **3.26** |

The adaptive workflow matched the fixed workflow's correct-outcome rate while reducing average tool calls by **approximately 48.7%**, calculated from the displayed averages. Counts include retries. Adaptive task completion also checks citations, tool selection, and approval policy. [Evaluation methodology](evaluations/README.md) · [Scenario-level results](evaluations/v2-results.json)

**Hosted model status.** OpenAI and Gemini integrations are implemented. An OpenAI `gpt-4.1-mini` trial returned a rate-limit error, and the deterministic fallback completed the test case correctly. Hosted-model performance evaluation remains pending.

## Quick start

Run from the repository root. Once the server is ready, open [the local workspace at port 8000](http://127.0.0.1:8000).

### Docker Compose with PostgreSQL and Go Ledger Engine

Requires Python 3.13 and a running Docker Engine with Compose. Docker builds the frontend and backend and fetches the Go Ledger Engine at a pinned revision.

```shell
python scripts/create_demo_env.py
docker compose up --build --wait
```

The generator creates an ignored local `.env` with disposable synthetic credentials if needed. The default stack seeds demo data and uses the **Simulated** investigation provider without a model API key. Open **Evaluation & health** to check ledger coverage. [Deployment and smoke-test instructions](docs/DEPLOYMENT.md#compose-with-go-ledger-engine-and-postgresql)

### Local Windows setup

Requires Python 3.13 and Node.js 22.12 or newer. Run these commands in PowerShell.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements-dev.txt
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run build
.\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
```

The default local startup migrates SQLite and seeds two synthetic merchants. It uses the simulated provider and fixture ledger evidence. Once the frontend is built, `.\scripts\Start-Demo.ps1` can launch the same workspace. [Local setup and POSIX commands](docs/DEPLOYMENT.md#local-demo)

## Reviewer walkthrough

Start with a fresh Meridian Commerce workspace as an **Operations analyst**.

1. In **Reconciliation**, enter `PAY-1043` in **Payment ID** and select **Start run**. Open **Delayed Settlement** and compare the expected and actual records.
2. Select **Investigate discrepancy**, then **Start investigation**. Review **Retrieved evidence**, **Decision timeline**, and the cited findings. In Compose, the payment has verified Go journal evidence. The offline setup uses a synthetic ledger observation.
3. Select **Review proposed action** and inspect the **Retry Settlement** impact and preconditions. Close the proposal, use **Demo access** to switch to **Approver**, then reopen it under **Approvals**. Confirm **Approve**, then select **Execute approved action** and confirm **Execute action** to apply the simulated correction.
4. Rerun reconciliation for `PAY-1043` and check for **No discrepancies in this run**. Open **Audit log** to trace the investigation, approval, and execution.
5. For `PAY-1042`, search in **Payments**, open the failed payment, and inspect the **Webhook timeline**. Select **Investigate with AI**, then **Start investigation**. The report cites the failed attempt as evidence of a gateway timeout and proposes **Flag Payment** for review. **Failure Spike** under **Anomalies** provides broader context.

[Two-to-three-minute demo script](docs/DEMO_SCRIPT.md) · [Workspace walkthrough](docs/PRODUCT_WALKTHROUGH.md)

## Product screenshots

The dashboard and gallery are captures of the running synthetic workspace from before V2 added the decision timeline.

<details>
<summary>Investigation workspace</summary>

![Gateway timeout investigation for PAY-1042 with cited evidence and a tool execution trace](docs/screenshots/investigation.png)

</details>

<details>
<summary>Reconciliation</summary>

![Results of payment-scoped reconciliation showing a delayed settlement](docs/screenshots/reconciliation.png)

</details>

<details>
<summary>Approval workflow</summary>

![Pending settlement retry showing impact, preconditions, supporting evidence, and approval controls](docs/screenshots/approval.png)

</details>

<details>
<summary>Mobile interface</summary>

![PayOps AI operations overview on mobile in light mode](docs/screenshots/mobile-light.png)

</details>

## System architecture

```mermaid
flowchart TB
    Web["React workspace"] --> API["FastAPI backend"]
    API --> Agent["Adaptive investigation agent"]
    API --> Reconcile["Deterministic reconciliation engine"]
    API --> Approval["Human approval workflow"]
    Agent --> Tools["Validated read-only tool registry"]
    Agent -.->|Eligible proposal| Approval
    Tools --> Reconcile
    Tools --> AppDB[("PayOps PostgreSQL")]
    Tools --> Ledger["Go Ledger Engine"]
    Reconcile --> AppDB
    Reconcile --> Ledger
    Ledger --> LedgerDB[("Ledger PostgreSQL")]
    Approval -->|Simulated correction| AppDB
    Approval --> Audit["Audit trail"]
    Agent --> Audit
    Reconcile --> Audit
    Audit --> AppDB
```

Compose runs separate application and ledger databases. PayOps reads journals through the Go service's HTTP API. Reconciliation stores scoped snapshots that an investigation can cite. [Architecture and contracts](docs/ARCHITECTURE.md)

### Agentic workflow

```mermaid
flowchart TB
    Goal["User objective"] --> Objective["Classify and scope the objective"]
    Objective --> Next{"Select next action"}
    Next -->|More evidence needed| Plan["Select from deterministically permitted read tools"]
    Plan --> Gate["Validate tool, arguments, and merchant scope"]
    Gate --> Run["Execute read-only tool"]
    Run --> Evidence["Observe evidence"]
    Evidence --> State["Update investigation state and hypotheses"]
    State --> Next
    Next -->|Ready to report or stop limit reached| Validate["Validate findings and citations"]
    Validate --> Report["Generate report"]
    Report -->|Eligible correction| Human["Human approval required before execution"]
```

Deterministic rules derive available actions from the objective and prior evidence. A provider can choose among the offered options. The registry rejects invalid or out-of-scope calls, and the loop enforces duplicate, step, time, and provider limits. The report can ask for clarification or record uncertainty when evidence is insufficient.

### Financial correctness

- **Money and journals.** Reconciliation compares and aggregates integers in currency minor units. The Go Ledger Engine records balanced double-entry postings. Live verification checks the posted transfer and both journal sides.
- **Idempotency and recovery.** Merchant-scoped request keys and webhook deduplication prevent duplicate effects on replay. Durable linkage intents and stable upstream keys let PayOps recover after a lost Go response, verify the transfer, and attach its journal references.
- **Approval and audit.** Investigation tools are read-only. An eligible recommendation becomes a proposal. The approval API authorizes a separate execution, revalidates current state and impact, and writes the mutation and audit event in one database transaction.
- **Merchant isolation and provenance.** Signed reviewer sessions scope reads and actions by merchant and role. Evidence identifies verified Go journals, synthetic fixtures, and missing or unavailable ledger evidence.

[Architecture decision records](docs/decisions/)

## Tech stack

| Layer | Technologies |
| --- | --- |
| Frontend | React, TypeScript, Vite, TanStack Query, React Router, Recharts |
| Backend | Python 3.13, FastAPI, Pydantic, Uvicorn, psycopg |
| Persistence | PostgreSQL 17 for Compose, SQLite for the offline demo |
| Ledger | Go Ledger Engine over HTTP with a separately migrated PostgreSQL database |
| Verification | pytest, coverage.py, Ruff, Vitest, Playwright, Docker Compose, GitHub Actions |

## Testing and performance

The CI workflow runs backend tests and offline evaluations, frontend checks, browser scenarios on both databases, and the Compose smoke test. [CI workflow](.github/workflows/verify.yml) · [V2 verification notes](docs/V2_UPGRADE_PLAN.md)

The recorded HTTP benchmarks used 10,000 synthetic payments for one merchant in a fresh file-backed SQLite database on Windows. They used one local FastAPI process, in-process HTTP, and the simulated provider. The V2 run completed 143 measured operations without errors while other local checks were running. [V1 benchmark](docs/benchmark-results.json) · [V2 benchmark](docs/benchmark-v2.json) · [Benchmark script](scripts/benchmark.py)

| Operation | V1 median / P95 | V2 median / P95 |
| --- | ---: | ---: |
| Overview | 249.80 / 535.19 ms | 340.80 / 665.55 ms |
| Filtered payments | 81.86 / 124.77 ms | 139.62 / 196.19 ms |
| Reconciliation | 1.45 / 3.14 s | 10.22 / 16.49 s |
| Investigation | 0.23 / 0.37 s | 1.13 / 1.75 s |

The recorded V2 run was slower across these endpoints. The one-time seed took 12.85 s in V1 and 97.87 s in V2. The reconciliation and investigation figures are based on 12 and 25 requests respectively. The benchmark excludes network, hosted-model, and live-ledger latency and uses a higher investigation quota in V2.

## Known limitations

- The environment uses synthetic payment and settlement records. Corrections are simulated.
- Investigations have bounded autonomy. They can use permitted evidence tools and propose eligible actions.
- Local reviewer mode allows synthetic role switching and mutations. The configurable hosted preview uses a fixed read-only viewer and blocks new investigations, role changes, and financial writes. [Hosted preview configuration](docs/DEPLOYMENT.md#shared-synthetic-preview)
- Hosted-model quality, cost, and latency remain unmeasured. The local benchmark covers a single synthetic workload.

## Documentation

| Guide | What it covers |
| --- | --- |
| [Architecture](docs/ARCHITECTURE.md) | Services, data flow, operational contracts, and trust boundaries |
| [V2 upgrade report](docs/V2_UPGRADE_PLAN.md) | Adaptive workflow changes and acceptance checks |
| [Evaluation methodology](evaluations/README.md) | Fixture design, comparators, and scoring |
| [Deployment guide](docs/DEPLOYMENT.md) | Local and Compose setup, preview configuration, and smoke testing |
| [Demo script](docs/DEMO_SCRIPT.md) · [Interview guide](docs/INTERVIEW_GUIDE.md) | Reviewer walkthrough and engineering discussion |
| [Architecture decision records](docs/decisions/) | Reconciliation, ledger boundaries, approvals, anomalies, and recovery |

## Demo video

Recording pending. [Two-to-three-minute demo script](docs/DEMO_SCRIPT.md)

---

Built with Codex assistance for the Razorpay AI Builders initiative.
