# Interview preparation

Run the walkthrough first. Then trace a payment, a reconciliation run, an investigation and its approval in that order. Open the records in the UI and correlate their identifiers in Audit.

## Code to read

| Area | Entry point |
| --- | --- |
| Session, HTTP validation, and request lifecycle | [main.py](../backend/app/main.py), [auth.py](../backend/app/auth.py) |
| Database and transaction adapter | [db.py](../backend/app/db.py) |
| Payments, incidents and payment rules | [finance.py](../backend/app/finance.py), [simulation.py](../backend/app/simulation.py), [domain.py](../backend/app/domain.py) |
| Exact reconciliation and anomaly calculations | [reconciliation.py](../backend/app/reconciliation.py), [anomalies.py](../backend/app/anomalies.py) |
| Evidence collection, model decisions and reports | [investigation.py](../backend/app/investigation.py), [investigation_tools.py](../backend/app/investigation_tools.py), [investigation_findings.py](../backend/app/investigation_findings.py), [providers.py](../backend/app/providers.py) |
| Approval, audit and execution | [approvals.py](../backend/app/approvals.py), [workflow_store.py](../backend/app/workflow_store.py) |
| Go service | [ledger.py](../backend/app/ledger.py), [upstream revision](https://github.com/ulekarsiddhant0-boop/ledger-engine/tree/50e0c969d4895148a01600df1aa423a85de77572) |
| Evaluation and performance | [evaluations](../evaluations), [benchmark.py](../scripts/benchmark.py) |

## Questions and answers

1. **What work does the product replace?** It gathers evidence and prepares a controlled response to a payment operations exception. Reconciliation and authorization remain backend responsibilities.
2. **Where does a request become tenant-scoped?** The session dependency verifies a signed cookie. Every domain query uses the merchant from that identity.
3. **Why can payment identifiers repeat?** Identifiers may be meaningful only within their merchant. Queries and constraints use compound identities where the resource requires them.
4. **How does a captured payment differ from a settlement?** Capture establishes that the provider accepted the collection. Settlement records the subsequent disbursement and can fail or arrive late.
5. **Why retain payment attempts?** A payment's latest state omits failed or retried attempts and their timestamps. Attempts let an operator reconstruct the incident.
6. **Why represent INR as paise?** Integer addition, comparison and recorded impact remain exact. Conversion happens only for display.
7. **Can you add an INR difference to a USD difference?** Handle each currency independently unless there is an explicit conversion policy with a documented rate and timestamp.
8. **What is a double-entry posting?** A journal records equal debit and credit totals in each applicable currency, using the account's normal side to interpret balance changes.
9. **Why call the ledger over HTTP?** Its database constraints, authorization and idempotent posting remain behind an owned service contract.
10. **How do you obtain a real ledger observation?** Fetch the posted transfer and its linked journal ID, then inspect matching account-history rows on each side.
11. **What does the ledger 404 mean?** A known upstream transfer is absent. Transport failures are recorded as availability issues, with different operational implications.
12. **How do you retry a posting after an ambiguous timeout?** Replay the exact payload with the same stable idempotency key and read its original result.
13. **What happens if two webhook deliveries arrive concurrently?** A uniqueness constraint and write transaction ensure one receipt applies the transition.
14. **What happens if two conflicting payment transitions arrive concurrently?** Each transition checks the current record inside the write transaction. The database serializes eligible mutations.
15. **Why record out-of-order events?** They are useful evidence. State changes still follow the state machine and last applicable event.
16. **Why store both provider and internal records?** Independent observations are required to detect stale internal state and provider-side mismatches.
17. **How do you detect a delayed settlement?** Compare a settlement due date and its recorded state against the run's as-of time.
18. **How do you avoid double-counting exposure?** Record each discrepancy separately, then de-duplicate overlapping exposure per affected payment and currency when aggregating.
19. **Why persist reconciliation runs?** They retain the evidence that was known at a point in time. A new run shows the effect of new events or a correction.
20. **What can the CSV reveal?** It exports discrepancy identifiers, severity and exact impact. A tenant check protects the report and formula-shaped cells are escaped.
21. **Why use explainable anomaly rules?** Operators can compare measured values, baseline and threshold. Seeded cases can demonstrate the rule, while real-world calibration requires representative data.
22. **What causes false positives?** Sparse time windows, holidays and one-off traffic shifts can dominate a baseline. Minimum samples and robust bounds limit that effect.
23. **Where does the workflow decide what to investigate?** It classifies the request into a bounded objective and uses structured evidence to select follow-up reads.
24. **What makes this workflow agentic?** It selects tools, observes their results, and chooses subsequent reads based on gaps. The report references the reads that support each material finding.
25. **What does the model decide?** A configured provider can choose among allowed tool names and rank verified candidate findings. Financial data and authorization remain deterministic.
26. **Why validate model outputs as structured data?** A typed boundary rejects unknown values and keeps tool selection and ranking inspectable.
27. **How does a tool prove merchant scope?** The orchestrator supplies tenant context. Typed tool inputs carry entity identifiers. Each finance read looks up the entity in that tenant.
28. **How do you handle instructions embedded in payment metadata?** Project only needed structured fields into evidence and model input. Treat retrieved text as data.
29. **How do you handle provider or tool failure?** Retry bounded transient operations, record error codes, default to deterministic selection where allowed, and describe insufficient evidence.
30. **How do you stop an investigation from running forever?** Bound read steps, tool duration, retry count and provider request timeout.
31. **Why distinguish confirmed and probable?** A trustworthy source can confirm an observed symptom, while the underlying explanation can remain uncertain.
32. **What does the UI show while a case runs?** It consumes live progress events and shows tool names, statuses and later their evidence. It can reload the persisted report.
33. **Why make approval and execution separate?** A person can review the evidence and record a decision before a deterministic, independently checked action.
34. **What prevents a stale settlement retry?** Execution rechecks the current settlement, the allowed transition and any approved impact under a database write transaction.
35. **What if execution is requested twice?** A conditional state claim allows one mutation and an audit record. Later attempts receive the existing outcome or a conflict.
36. **Why use a savepoint for an approved action?** An invalid action can roll back its financial work while persisting a failed approval and audit.
37. **What do audit events contain?** Merchant, actor, action, entity, timestamp and structured details. Agent events use the investigation ID to link tool and completion state.
38. **What are the evaluation labels?** Independent scenario expectations for causes, citations, abstention and policy. They stay outside workflow inputs.
39. **How do you interpret offline accuracy?** It describes the deterministic simulated workflow on seeded cases. It does not estimate a hosted model's accuracy or external incident coverage.
40. **How should you read the performance report?** Check dataset, hardware, transport, concurrency, error rates and P95 before comparing the measurements.
41. **Where might 100,000-payment reconciliation slow down?** Full snapshot reads, grouping and persisted discrepancy details may dominate. Measure query plans and compare a bounded time window.
42. **Why are PostgreSQL and SQLite performance numbers distinct?** They have different locking, connection and execution characteristics. SQLite enables lightweight local verification.
43. **How do you debug a failed browser action?** Match the request ID with a structured log, then follow the entity and tool identifiers into Audit.
44. **What must change for a real deployment?** Establish authenticated membership, controls for secrets and egress, audit retention, backup and incident procedures, and independently verify all financial integration requirements.

## Practice without assistance

- Add a reconciliation rule for a newly supported provider status, then prove that overlapping findings do not overcount impact.
- Implement a merchant-scoped evidence reader for an existing record type and add a timeout regression test.
- Disable the Go ledger and compare the error presented to the operator with the behavior for a missing transfer.
- Write a test for duplicate webhook deliveries and explain what would break if the check and insert used separate transactions.
- Add a dashboard metric derived from payment queries and verify it within a small deterministic fixture.
- Run the benchmark and use PostgreSQL `EXPLAIN (ANALYZE, BUFFERS)` on a disposable database to test one suspected query bottleneck.
- Add an injected incident and evaluate case classification, evidence selection and false positives.
- Add a precondition to settlement retry, test stale approvals, and use the Audit view to confirm the action history.
