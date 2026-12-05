# Two-to-three-minute demo

Start with a newly seeded Meridian Commerce workspace as Analyst. Use the Approval Center as the Approver later in the demo. The two modes are selectable demo identities.

| Time | Show | Say |
| --- | --- | --- |
| 0:00–0:25 | Overview and reconciliation queue | “Meridian's synthetic workspace tracks payment volume, settlements and exceptions. This case begins with an overdue settlement.” |
| 0:25–0:55 | Filter a reconciliation run to `PAY-1043`. Open the delayed settlement and compare the amount and status. | “Deterministic rules identify the exception and compute its impact in minor units.” |
| 0:55–1:30 | Investigate the payment. Watch the progress events, expand payment, ledger and settlement evidence, then inspect the proposal. | “The workflow reads merchant-scoped sources and cites them. An elapsed due date establishes the delay. A provider-side root cause needs more evidence.” |
| 1:30–2:10 | Switch to Approver. Review risk and impact. Approve and then execute the settlement retry. | “A person reviews the proposal. Execution rechecks the state and records the change.” |
| 2:10–2:35 | Reconcile `PAY-1043` again and open Audit. | “The new snapshot shows the result, and audit connects the investigation, decision and action.” |
| 2:35–2:55 | Open Anomalies or search `PAY-1042` under Payments. | “For a payment incident, the system can walk from a seeded gateway failure spike to evidence of a timeout on a specific payment.” |

When recording the ledger-enabled version, confirm `ledger_mode` is `ledger_engine` in readiness and that the payment detail names the Go ledger source. In the offline demo, introduce the source as a synthetic ledger observation. Use a fresh seed or controlled reset before re-recording the corrected settlement.
