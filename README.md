# PayOps AI

**Agentic Payment Operations & Reconciliation Platform**

PayOps AI compares payment, provider, settlement, and ledger records to detect discrepancies. A bounded investigation gathers merchant-scoped evidence, and an operator approves eligible simulated corrections. Each step leaves an audit trail.

[![Verify PayOps AI](https://github.com/ulekarsiddhant0-boop/payops-ai/actions/workflows/verify.yml/badge.svg)](https://github.com/ulekarsiddhant0-boop/payops-ai/actions/workflows/verify.yml)
[![Backend: FastAPI](https://img.shields.io/badge/backend-FastAPI-009688)](backend/requirements.txt)
[![Frontend: React](https://img.shields.io/badge/frontend-React-149ECA)](frontend/package.json)
[![Go Ledger Engine](https://img.shields.io/badge/ledger-Go%20Ledger%20Engine-00ADD8)](services/ledger/Dockerfile)
[![Database: PostgreSQL](https://img.shields.io/badge/database-PostgreSQL-4169E1)](docker-compose.yml)

## Product Demo

**[Open the live PayOps AI demo](https://payops-ai-demo.onrender.com/)** · **[Full Product Walkthrough (3 min 34 sec)](https://youtu.be/0b1fobEtYlg?si=eoFMV1BXnb3cXlaS)**

Watch the complete end-to-end PayOps AI product walkthrough, demonstrating financial discrepancy detection, adaptive investigations, evidence-backed recommendations, human-approved corrective actions, reconciliation verification, auditability, and engineering evaluation.

[![Play the PayOps AI full product walkthrough on YouTube](https://i.ytimg.com/vi/bMcme8iQKD8/maxresdefault.jpg)](https://youtu.be/0b1fobEtYlg?si=eoFMV1BXnb3cXlaS)

[Reviewer demo](#reviewer-demo) · [Quick start](#quick-start) · [Quick product walkthrough](#quick-product-walkthrough) · [Verification](#engineering-verification) · [Documentation](#documentation)

## Reviewer demo

The interactive demo gives each browser a temporary Meridian Commerce workspace with synthetic financial records, a simulated investigation provider, and fixture ledger evidence.

1. Open **Reconciliation**, enter `PAY-1043` in **Payment ID**, and select **Start run**.
2. Open **Delayed Settlement**, select **Investigate discrepancy**, and start the investigation. Review the retrieved evidence, decision timeline, hypotheses, and proposed settlement retry.
3. Use **Demo access** to switch to **Approver**. Open the proposal in **Approvals**, approve it, and execute the simulated retry.
4. Rerun reconciliation for `PAY-1043` and check that the run finds no discrepancies. Open **Audit log** for the correction history and **Evaluation & health** for engineering results.

Use **Restart demo** to restore fresh synthetic records. On Render Free, the app can take about a minute to wake after 15 minutes of inactivity. A service restart, redeploy, or spin-down clears the temporary workspaces. [Render deployment](docs/DEPLOYMENT.md#interactive-demo-on-render) · [Render Free limits](https://render.com/docs/free)

![PayOps AI operations dashboard showing payment trends, settlement health, and the operations queue](docs/screenshots/overview.png)

## Quick start

Run from the repository root. Once the server is ready, open [the local workspace at port 8000](http://127.0.0.1:8000).

### Docker Compose

Requires Python 3.13 and Docker Engine with Compose. This setup starts PayOps, PostgreSQL, and the pinned Go Ledger Engine.

```shell
python scripts/create_demo_env.py
docker compose up --build --wait
```

On first run, the generator writes disposable demo credentials to an ignored local `.env`. The default stack seeds synthetic records and uses the **Simulated** investigation provider. [Deployment and smoke test](docs/DEPLOYMENT.md#compose-with-go-ledger-engine-and-postgresql)

### Local Windows setup

Requires Python 3.13 and Node.js 22.12 or newer. Run these commands in PowerShell.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements-dev.txt
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run build
.\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
```

Local startup migrates SQLite and seeds two merchants with fixture ledger evidence. After building the frontend, `.\scripts\Start-Demo.ps1` can launch the same workspace. [Local setup and POSIX commands](docs/DEPLOYMENT.md#local-demo)

## Quick product walkthrough

Start in a fresh Meridian Commerce workspace as an **Operations analyst**.

1. In **Reconciliation**, enter `PAY-1043` in **Payment ID**, select **Start run**, and open **Delayed Settlement**.
2. Select **Investigate discrepancy** and **Start investigation**. Review **Retrieved evidence**, **Decision timeline**, and **Hypotheses**. Compose can verify this payment against a live Go journal.
3. Open **Review proposed action** and check the **Retry Settlement** impact and preconditions. Close the proposal, switch to **Approver** using **Demo access**, and reopen it in **Approvals**. Approve it, then execute the simulated retry.
4. Rerun reconciliation for `PAY-1043` and check for **No discrepancies in this run**. Open **Audit log** to trace the approval and execution.
5. In **Payments**, open `PAY-1042` and select **Investigate with AI**, then **Start investigation**. The report cites a gateway timeout and proposes **Flag Payment** for review.

[Workspace walkthrough](docs/PRODUCT_WALKTHROUGH.md) · [V2 product screenshots](docs/PRODUCT_WALKTHROUGH.md#v2-screenshots)

## System architecture

React and TypeScript use a same-origin FastAPI API. Reconciliation compares records in integer currency minor units and stores scoped snapshots. Compose uses separate PostgreSQL databases for PayOps and the Go Ledger Engine. PayOps verifies double-entry journals through the ledger's HTTP API and uses durable intents and idempotent replay to recover from lost responses. [System diagrams and financial invariants](docs/ARCHITECTURE.md)

```mermaid
flowchart TB
    Goal["Classify and scope user objective"] --> Next{"Select next action"}
    Next -->|More evidence needed| Tools["Select and validate a permitted read-only tool"]
    Tools --> Observe["Execute tool and observe evidence"]
    Observe --> State["Update investigation state and hypotheses"]
    State --> Next
    Next -->|Ready to report or budget reached| Report["Validate findings and generate report"]
    Report -->|Eligible correction| Human["Human approval before execution"]
```

Deterministic rules derive available actions and enforce merchant scope, duplicate-call checks, and execution budgets. Approval execution revalidates financial state and commits the simulated correction and audit event in one transaction.

## Engineering verification

| V2 merge CI | Result |
| --- | --- |
| GitHub Actions | **3/3 jobs passed** on `main` at `735e936` |
| Backend | **141 tests passed**, **89% app line coverage**, including live Go ledger integration |
| Frontend | **17 tests passed** in Vitest and **7 Playwright scenarios passed on each database**, SQLite and PostgreSQL |
| Docker Compose | Healthy PostgreSQL, Go ledger, and PayOps services. The smoke test verified live journal evidence, approval, execution, audit, and clean reconciliation. |

[GitHub Actions run](https://github.com/ulekarsiddhant0-boop/payops-ai/actions/runs/47605098659) · [Verification history and reproduction commands](docs/VERIFICATION.md)

### Offline investigation evaluation

The adaptive workflow completed **81/81 controlled offline scenarios**, with **zero unsupported claims** under the fixture rubric and **zero unauthorized tool executions**. The suite uses fresh synthetic SQLite fixtures, simulated provider decisions, and injected faults.

| Workflow | Correct lead finding or abstention | Mean recorded tool calls |
| --- | ---: | ---: |
| Single-record baseline | 26 / 81 | — |
| Fixed multi-source workflow | 81 / 81 | 6.35 |
| Adaptive investigation workflow | 81 / 81 | 3.26 |

The adaptive workflow matched the fixed workflow's correct-outcome rate and used **approximately 48.7% fewer calls** using the displayed averages, including retries. [Methodology](evaluations/README.md) · [Scenario-level results](evaluations/v2-results.json)

OpenAI and Gemini integrations are implemented. A `gpt-4.1-mini` trial hit a provider rate limit, and deterministic fallback completed the scenario. **Hosted-model performance evaluation remains pending.**

### Performance and scope

In the local 10,000-payment SQLite benchmark, V2 reconciliation was slower than V1 (median/P95 **10.22/16.49 s** versus **1.45/3.14 s**). Investigation also slowed (**1.13/1.75 s** versus **0.23/0.37 s**). The measurements use one synthetic merchant, one process, in-process HTTP, and a simulated provider. [V1 artifact](docs/benchmark-results.json) · [V2 artifact](docs/benchmark-v2.json) · [Full benchmark comparison and limits](docs/VERIFICATION.md#performance-benchmarks)

Payments and corrections are synthetic. The interactive demo restricts each browser to analyst and approver roles in a temporary workspace. The shared synthetic preview uses a fixed viewer for read-only access. [Preview configuration](docs/DEPLOYMENT.md#shared-synthetic-preview)

## Documentation

| Document | Contents |
| --- | --- |
| [Architecture](docs/ARCHITECTURE.md) · [Decision records](docs/decisions/) | Service boundaries, finance, reconciliation, and ledger recovery |
| [Deployment](docs/DEPLOYMENT.md) · [Product walkthrough](docs/PRODUCT_WALKTHROUGH.md) | Setup, smoke tests, and workspace usage |
| [Verification](docs/VERIFICATION.md) · [Changelog](docs/CHANGELOG.md) | Reproduction, benchmarks, release history, and known gaps |
| [Evaluation methodology](evaluations/README.md) | Synthetic fixtures, comparators, and scoring |

Developed with Codex assistance.
