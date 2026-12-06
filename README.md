# PayOps AI

PayOps AI is an agentic payment operations workspace built for the Razorpay AI Builders initiative with Codex assistance. It helps an operator follow a synthetic payment incident from a deterministic discrepancy or anomaly through an evidence-backed investigation, human approval, and an audited resolution.

**Synthetic demo.** All payments, merchants, customers, settlement retries and accounting postings are simulated. The default investigation provider is deterministic and labeled **Simulated**.

![PayOps AI operations overview in the running synthetic workspace](docs/screenshots/overview.png)

## Start the demo

Run from this repository with Python 3.13 and Node 22.12 or newer. On Windows, activate with `./.venv/Scripts/Activate.ps1` in place of the POSIX activation line.

```shell
python -m venv .venv
. .venv/bin/activate
python -m pip install -r backend/requirements-dev.txt
npm --prefix frontend ci
npm --prefix frontend run build
python -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
```

Open [PayOps AI](http://127.0.0.1:8000). The default demo initializes SQLite and seeds two merchants. The app starts as a Meridian Commerce analyst. Settings lets a reviewer switch to Approver or Administrator. The reviewer build uses synthetic demo identities, with merchant- and role-scoped checks enforced by the API.

On Windows PowerShell start an existing build with `./scripts/Start-Demo.ps1`. The script supports the workspace's portable Python dependencies when they are available. For Compose with PostgreSQL and the original Go ledger, generate a local environment file and build the stack.

```shell
python scripts/create_demo_env.py
docker compose up --build --wait
```

See [deployment and environment configuration](docs/DEPLOYMENT.md).

## Reviewer journey

1. Open **Reconciliation** and run a comparison for `PAY-1043`.
2. Investigate its delayed settlement. Review payment, settlement, and ledger evidence produced by actual tool calls.
3. Open the proposal. Switch to Approver, approve the retry, and execute it.
4. Rerun the same reconciliation scope and inspect the audit trail.
5. Search **Payments** for `PAY-1042` to investigate a gateway timeout or open **Anomalies** for the broader failure pattern.
6. Open **Evaluation & health** to compare the recorded evaluation runs and check ledger coverage.

[Two-to-three-minute demo script](docs/DEMO_SCRIPT.md) · [Workspace walkthrough](docs/PRODUCT_WALKTHROUGH.md)

Screens from the running demo include [an investigation with evidence](docs/screenshots/investigation.png), [a scoped reconciliation run](docs/screenshots/reconciliation.png), [a pending settlement retry](docs/screenshots/approval.png), and [light mode on mobile](docs/screenshots/mobile-light.png).

## System design

```mermaid
flowchart LR
    Browser[React workspace] --> API[FastAPI]
    API --> Core[Finance and reconciliation]
    API --> Agent[Bounded investigation]
    Agent --> Core
    Agent --> Approval[Approval record]
    API --> Approval
    Approval --> Core
    Core --> DB[(PayOps database)]
    Agent --> DB
    Core --> Ledger[Go Ledger Engine]
    Ledger --> LedgerDB[(Ledger PostgreSQL)]
```

Money is recorded and compared in integer minor units. Deterministic reconciliation stores time-scoped results that the agent can explain through evidence. A signed session scopes reads and actions to a merchant. Approval execution claims one eligible record, revalidates state and financial impact, and writes audit state in the same transaction.

The Go adapter uses the published Ledger Engine transfer and account-history APIs at a pinned revision. Compose uses separate application and upstream databases. The demo links up to 24 eligible captures per merchant to live Go journals, including `PAY-1043`. Payment and reconciliation screens distinguish verified journals, synthetic fixtures, and unavailable evidence.

[Architecture, contracts, and design decisions](docs/ARCHITECTURE.md) · [Implementation plan](docs/IMPLEMENTATION_PLAN.md)

## Verification

```shell
python -m pytest --cov=app --cov-report=term-missing
python -m ruff check backend evaluations scripts
npm --prefix frontend test
npm --prefix frontend run lint
npm --prefix frontend run build
npm --prefix frontend exec -- playwright install chromium
npm --prefix frontend run test:e2e
```

Playwright starts a fresh temporary SQLite workspace on port 8010. Set `PAYOPS_E2E_DATABASE_URL` to test a dedicated PostgreSQL database, or `PAYOPS_BASE_URL` to use a separately managed server with a disposable database. The browser suite adds synthetic incidents, investigations and approvals.

On PowerShell set `$env:PYTHONPATH = 'backend'` before running the benchmark. Use `export PYTHONPATH=backend` on POSIX.

```shell
python -m evaluations.run --require-pass
python -m evaluations.v2 --require-pass
python scripts/benchmark.py
```

See the [V2 acceptance results](docs/V2_UPGRADE_PLAN.md), [V2 benchmark](docs/benchmark-v2.json), and [V1 verification record](docs/PROGRESS.md). The recorded evaluations measure behavior on synthetic scenarios. Real-model accuracy, costs, and latency require separately configured credentials and evaluation.

## Repository

| Path | Contents |
| --- | --- |
| `frontend/` | React/TypeScript workspace, component tests, Playwright |
| `backend/` | FastAPI, database migrations, finance, workflow, approvals, tests |
| `services/ledger/` | Build definition for the upstream Go service |
| `evaluations/` | Seeded scenarios, scoring, and reports |
| `scripts/` | Demo startup, environment generation and benchmarks |
| `docs/` | Architecture, verification, demo and interview guides |
| `.github/workflows/` | CI verification workflow for GitHub |

## Submission notes

The application is scoped to synthetic operations and disposable reviewer environments. A shared synthetic preview can use the fixed [read-only viewer](docs/DEPLOYMENT.md#shared-synthetic-preview). Production use would require authenticated workspace membership, externally retained audit records, payment-provider contracts, and separate security and finance validation.

[Interview guide with 44 questions and practice exercises](docs/INTERVIEW_GUIDE.md)
