# Product walkthrough

PayOps AI helps an operator turn an exception into an evidence-backed, reviewable action. Use the seeded Meridian Commerce workspace for the delayed settlement and gateway timeout examples. [Quick product walkthrough](../README.md#quick-product-walkthrough)

| Workspace | What to do |
| --- | --- |
| Overview | Review captured volume, success rate, pending settlement exposure and recent exceptions. |
| Payments | Search for `PAY-1042` or `PAY-1043`, inspect the event history, and start an investigation. |
| Reconciliation | Run a payment- or date-scoped comparison, inspect evidence, and export the discrepancy rows. |
| Investigations | Ask why an exception occurred. Review the decision timeline, hypotheses, citations, and tool activity. |
| Settlements | Inspect expected settlement timing, actual state and its source payment. |
| Anomalies | Review the observation, historical baseline and threshold that triggered an alert. |
| Approvals | Switch to Approver, review a proposal, record a decision and execute a current approval. |
| Audit log | Trace actions and tool evidence using the persisted identifiers and timestamps. |
| Simulation Lab | Switch to Administrator to inject a controlled scenario or reset the selected merchant. |
| Evaluation & health | Inspect recorded offline evaluation results, provider mode, database readiness, and ledger coverage. |
| Settings | Switch synthetic workspace or demo role and inspect runtime provider configuration. |

Try switching to Northstar Retail after starting a Meridian investigation. A Meridian-only investigation or approval ID will be unavailable there even when a payment display ID is shared between merchants.

## V2 screenshots

These captures use the running V2 application with seeded SQLite data, the simulated provider, and fixture ledger evidence. The Compose setup enables live Go journal verification. [Deployment guide](DEPLOYMENT.md#compose-with-go-ledger-engine-and-postgresql)

### Adaptive investigation

![PAY-1043 investigation report with the decision timeline, hypotheses, findings, and tool execution](screenshots/investigation.png)

![PAY-1043 hypotheses and retrieved evidence with a synthetic ledger observation expanded](screenshots/investigation-evidence.png)

### Reconciliation and approval

![Payment-scoped reconciliation showing a delayed settlement for PAY-1043](screenshots/reconciliation.png)

![Pending settlement retry showing preconditions, impact, evidence, and approval controls](screenshots/approval.png)

### Evaluation and system health

![Evaluation and health workspace showing recorded offline results and service readiness](screenshots/evaluation-health.png)

### Mobile overview

![PayOps AI operations overview on mobile in light mode](screenshots/mobile-light.png)
