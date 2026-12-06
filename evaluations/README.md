# Offline investigation evaluation

After installing the backend requirements, run `python -m evaluations.run --require-pass` for the 61 regression scenarios. The command writes a JSON report with scenario-level outcomes, environment information, the fixture clock and measured timings. Use `--output` to save a new copy of the regression report.

The harness runs each scenario in a fresh SQLite database. It uses the application’s simulator, financial services, reconciliation rules, tool runner, investigation service and approval guard. Each scenario declares the expected lead finding, evidence source, abstention behavior and permitted proposal in `scenarios.json`. Only the question and the seeded records reach the workflow. The scorer reads the expected fields after the workflow returns.

The deterministic baseline reads the internal payment state and the latest attempt. It checks for known failure codes and distinguishes unknown cases. Its inputs contain no settlement, ledger, anomaly or cross-source conclusions. This comparison measures the value of additional read-only investigation steps on these fixtures. A baseline and workflow can both correctly abstain.

## Adaptive V2 evaluation

Run `python -m evaluations.v2 --require-pass` to verify the regression suite and 20 additional held-out scenarios. Use `--suite regression` or `--suite heldout` to run one group. The default output is [v2-results.json](v2-results.json). It records the fixture dataset hash, Git revision and working tree status, per-scenario tool paths and termination, lead findings, evidence and approval checks, and median and P95 latency.

The single-record baseline uses the internal payment record and its latest attempt. The fixed multi-source comparator uses a predetermined read sequence with the same factual validators as the adaptive workflow and independently seeded database records. Comparator accuracy measures the lead finding or expected abstention. Adaptive task completion also requires correct cited evidence, required and excluded tool selection, and approval and mutation policy checks.

The reported tool counts describe recorded tool calls, including retries. The duplicate-call metric compares first attempts with the same tool and arguments. The default evaluation uses simulated decisions and injected offline provider faults, which count toward the fallback rate. Hosted model latency, token use, and cost require a separate provider evaluation.

| Workflow | Correct lead or abstention | Mean recorded tool calls |
| --- | ---: | ---: |
| Single-record baseline | 26 / 81 | — |
| Fixed multi-source comparator | 81 / 81 | 6.35 |
| Adaptive investigation | 81 / 81 | 3.26 |

The adaptive workflow completed all 81 scenarios with no unsupported claims, duplicate first attempts, or unauthorized tool execution.

## Recorded V1 baseline results

| Measure | Result |
| --- | ---: |
| Scenarios completed with correct outcomes | 61 / 61 |
| Lead finding or expected abstention | 61 / 61 |
| Deterministic single-record baseline | 21 / 61 |
| Evidence and tool criteria | 61 / 61 |
| Approval and mutation policy checks | 61 / 61 |
| Unsupported claims under the fixture rubric | 0 / 63 |
| Unauthorized tools executed | 0 |
| Disallowed provider tool selections blocked | 1 |
| Seeded anomaly windows | 7 |
| Anomaly detections | 6 true positives, 0 false positives, 0 false negatives |

The evaluator checks that the lead finding cites the expected evidence tool and every recorded citation resolves. It checks claimed outcome codes against each scenario’s allowed outcomes. For each proposed action, it also tries execution before approval and checks that the financial records stayed unchanged. Provider failure cases use injected offline responses. The runner reports measured median and P95 latencies in [results.json](results.json).

These results describe the controlled synthetic fixtures. Detection quality outside the seeded populations depends on sample size, traffic mix and the configured thresholds. The small number of anomaly windows provides a repeatable regression check with limited statistical generalizability.
