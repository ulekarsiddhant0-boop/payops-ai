# Offline investigation evaluation

Run `python evaluations/run.py --require-pass` after installing the backend requirements. The command writes a JSON report with scenario-level outcomes, environment information, the fixture clock and measured timings. `--output` accepts a separate results path.

The harness runs each scenario in a fresh SQLite database. It uses the application’s simulator, financial services, reconciliation rules, tool runner, investigation service and approval guard. Each scenario declares the expected lead finding, evidence source, abstention behavior and permitted proposal in `scenarios.json`. Only the question and the seeded records reach the workflow. The scorer reads the expected fields after the workflow returns.

The deterministic baseline reads the internal payment state and the latest attempt. It checks for known failure codes and distinguishes unknown cases. Its inputs contain no settlement, ledger, anomaly or cross-source conclusions. This comparison measures the value of additional read-only investigation steps on these fixtures. A baseline and workflow can both correctly abstain.

## Recorded simulated results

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

These are controlled regression fixtures, and their results reflect the local workflow and seeded records. Detection quality outside the seeded populations depends on sample size, traffic mix and the configured thresholds. The small number of anomaly windows provides a repeatable regression check with limited statistical generalizability. The provider evaluation and single-pass real-model comparison are pending. No remote model calls, token usage or price estimates were recorded.
