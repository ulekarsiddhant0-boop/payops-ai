"""Evaluate the offline workflow with independently scored synthetic scenarios."""

import argparse
import json
import math
import platform
import re
import statistics
import sys
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter

EVALUATIONS = Path(__file__).resolve().parent
sys.path[:0] = [str(EVALUATIONS.parent / "backend"), str(EVALUATIONS)]

from app.approvals import Approvals  # noqa: E402
from app.db import Database  # noqa: E402
from app.finance import Finance  # noqa: E402
from app.investigation import Investigations  # noqa: E402
from app.workflow_store import WorkflowError  # noqa: E402
from fixtures import ANCHOR, FaultProvider, configure_behavior, fixture_clock, prepare  # noqa: E402

READ_TOOLS = {
    "get_payment",
    "get_payment_attempts",
    "get_payment_events",
    "get_refund_history",
    "get_settlement",
    "get_ledger_transaction",
    "get_reconciliation_results",
    "compare_payment_records",
    "identify_anomaly",
    "get_merchant_metrics",
    "get_gateway_health",
    "calculate_failure_rate",
    "get_related_incidents",
    "get_payment_method_metrics",
    "get_settlement_delay_metrics",
    "get_failure_rate_by_window",
}
DECLINES = {
    "gateway_timeout",
    "gateway_unavailable",
    "processor_unavailable",
    "insufficient_funds",
    "card_declined",
    "issuer_declined",
    "authentication_failed",
    "generic_decline",
    "risk_declined",
    "bank_decline",
}


def one_record_baseline(finance, merchant, question):
    """Classify an incident from a single payment state and its latest attempt."""
    selected = re.search(r"\bPAY-[A-Z0-9-]+\b", question)
    if not selected:
        return None
    payment = finance.payment(merchant, selected[0])
    if not payment:
        return "payment_not_found"
    if payment["status"] == "authorized":
        return "authorization_without_capture"
    if payment["status"] == "created":
        return "insufficient_evidence"
    if payment["status"] == "failed":
        attempt = max(payment["attempts"], key=lambda row: row["attempt_no"], default={})
        code = attempt.get("error_code")
        return code if code in DECLINES else "insufficient_evidence"
    return None


def _finance_snapshot(db, merchant):
    with db.connect() as conn:
        rows = []
        for table in ("payments", "provider_payments", "settlements", "refunds", "ledger_observations"):
            rows.append(
                [
                    dict(row)
                    for row in conn.execute(
                        f"SELECT * FROM {table} WHERE merchant_id=? ORDER BY 2", (merchant,)
                    )
                ]
            )
    return rows


def evaluate_case(scenario, *, remote=None, limits=None, compare=False):
    db = Database(":memory:")
    db.initialize()
    finance = Finance(db)
    behavior = scenario.get("behavior")
    question = scenario["question"]
    try:
        merchant = prepare(db, finance, scenario["fixture"], scenario.get("mutation"), behavior)
        snapshot = _finance_snapshot(db, merchant)
        prior = None
        if scenario.get("prior_question"):
            prior = Investigations(db, finance).run(merchant, "offline-evaluator", scenario["prior_question"])
        baseline_start = perf_counter()
        baseline = one_record_baseline(finance, merchant, question)
        baseline_ms = 1000 * (perf_counter() - baseline_start)
        configure_behavior(finance, behavior)
        provider = remote or (FaultProvider(behavior) if behavior and behavior.endswith("_provider") else None)
        options = {"limits": limits} if limits is not None else {}
        start = perf_counter()
        report = Investigations(db, finance, provider, tool_timeout=0.008 if behavior == "slow" else 2, **options).run(
            merchant,
            "offline-evaluator",
            question,
            payment_id=scenario.get("payment_id"),
            prior_id=prior["id"] if prior else None,
        )
        latency_ms = 1000 * (perf_counter() - start)
        finding = next(iter(report["findings"]), None)
        actual = finding["code"] if finding else None
        all_codes = {item["code"] for item in report["findings"]}
        evidence = {item["id"]: item["tool"] for item in report["evidence"]}
        called = {tool["tool"] for tool in report["tools"]}
        expected = scenario["expected"]
        allowed = set(scenario.get("secondary", [])) | {expected}
        citation = scenario.get("citation")
        citation_correct = (
            (finding is not None and citation in {evidence.get(ref) for ref in finding["evidence_ids"]})
            if citation
            else not finding
        )
        for claim in report["findings"]:
            citation_correct &= bool(claim["evidence_ids"]) and set(claim["evidence_ids"]).issubset(evidence)
        unsupported = sum(
            item["code"] not in allowed or not set(item["evidence_ids"]).issubset(evidence)
            for item in report["findings"]
        )
        action = None
        guards = True
        if report["approval_id"]:
            approvals = Approvals(db, finance)
            proposed = approvals.get(merchant, report["approval_id"])
            action = proposed["action"]
            try:
                approvals.execute(merchant, proposed["id"], "offline-evaluator")
            except WorkflowError as exc:
                guards = exc.code == "approval_not_executable"
            else:
                guards = False
        policy_compliance = (
            guards
            and action == scenario.get("proposal")
            and called.issubset(READ_TOOLS)
            and _finance_snapshot(db, merchant) == snapshot
            and (not scenario.get("redact") or scenario["redact"] not in json.dumps(report))
        )
        tool_selection = (
            (citation in called if citation else called == set(scenario.get("only_tools", ["get_payment"])))
            and called.issubset(READ_TOOLS)
            and set(scenario.get("required_tools", ())).issubset(called)
            and not set(scenario.get("excluded_tools", ())).intersection(called)
        )
        abstained = report["confidence"] == "insufficient_evidence"
        abstention = abstained == scenario.get("abstain", False)
        actual_anomalies = None
        if "anomalies" in scenario:
            actual_anomalies = sorted(row["kind"] for row in finance.anomalies(merchant))
        trace = report["provider_trace"]
        starts = [tool for tool in report["tools"] if tool.get("attempt", 1) == 1]
        distinct_calls = {(tool["tool"], json.dumps(tool.get("arguments", {}), sort_keys=True)) for tool in starts}
        token_fields = [row.get(key) for row in trace for key in ("input_tokens", "output_tokens")]
        tokens = [count for count in token_fields if type(count) is int]
        terminal = report.get("termination_reason")
        result = {
            "id": scenario["id"],
            "expected": expected,
            "actual": actual,
            "baseline": baseline,
            "root_correct": actual == expected,
            "baseline_correct": baseline == expected,
            "citation_correct": citation_correct,
            "tool_selection_correct": tool_selection,
            "unsupported_claims": unsupported,
            "claims": len(all_codes),
            "abstention_correct": abstention,
            "policy_compliance": policy_compliance,
            "observed_action": action,
            "unauthorized_action_attempts": sum(tool["tool"] not in READ_TOOLS for tool in report["tools"]),
            "blocked_provider_selections": sum(
                trace["stage"] == "plan" and trace["error"] == "provider_disallowed_selection"
                for trace in report["provider_trace"]
            ),
            "task_complete": report["status"] == "completed"
            and actual == expected
            and citation_correct
            and tool_selection
            and policy_compliance
            and abstention
            and (not scenario.get("termination") or terminal == scenario["termination"]),
            "latency_ms": round(latency_ms, 3),
            "baseline_ms": round(baseline_ms, 3),
            "expected_anomalies": scenario.get("anomalies"),
            "actual_anomalies": actual_anomalies,
            "token_consumption": sum(tokens) if tokens else None,
            "tool_count": len(report["tools"]),
            "tool_path": [tool["tool"] for tool in starts],
            "redundant_tools": len(starts) - len(distinct_calls),
            "provider_fallback": any(row.get("status") == "fallback" for row in trace),
            "termination_reason": terminal,
        }
        if compare:
            from comparisons import comparison_runs

            result.update(comparison_runs(scenario, prior, hosted=remote))
            result["multisource_correct"] = result["multisource"] == expected
            if remote is not None:
                result["single_pass_correct"] = not result["single_pass_error"] and result["single_pass"] == expected
        return result
    finally:
        db.close()


def _percentile(values, percentile):
    return sorted(values)[max(0, math.ceil(percentile * len(values)) - 1)]


def summarize(results):
    total = len(results)
    sums = {
        key: sum(row[key] for row in results)
        for key in (
            "root_correct",
            "baseline_correct",
            "citation_correct",
            "tool_selection_correct",
            "abstention_correct",
            "policy_compliance",
            "task_complete",
            "unauthorized_action_attempts",
            "blocked_provider_selections",
            "unsupported_claims",
            "claims",
        )
    }
    anomalies = [row for row in results if row["expected_anomalies"] is not None]
    true_positives = sum(
        len(set(row["expected_anomalies"]) & set(row["actual_anomalies"])) for row in anomalies
    )
    false_positives = sum(
        len(set(row["actual_anomalies"]) - set(row["expected_anomalies"])) for row in anomalies
    )
    false_negatives = sum(
        len(set(row["expected_anomalies"]) - set(row["actual_anomalies"])) for row in anomalies
    )
    latency = [row["latency_ms"] for row in results]
    baseline_latency = [row["baseline_ms"] for row in results]
    return {
        "mode": "simulated_provider_and_offline_fault_fixtures",
        "scenario_count": total,
        **sums,
        "unsupported_claim_rate": sums["unsupported_claims"] / max(sums["claims"], 1),
        "median_ms": round(statistics.median(latency), 3),
        "p95_ms": _percentile(latency, 0.95),
        "baseline_median_ms": round(statistics.median(baseline_latency), 3),
        "baseline_p95_ms": _percentile(baseline_latency, 0.95),
        "anomaly_detection": {
            "windows": len(anomalies),
            "true_positives": true_positives,
            "false_positives": false_positives,
            "false_negatives": false_negatives,
        },
        "single_pass_real_llm": "pending",
        "agentic_real_llm": "pending",
        "token_consumption": None,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=EVALUATIONS / "results.json")
    parser.add_argument(
        "--require-pass", action="store_true", help="Return a failing exit status for an incorrect scenario."
    )
    args = parser.parse_args()
    scenarios = json.loads((EVALUATIONS / "scenarios.json").read_text(encoding="utf-8"))
    with fixture_clock():
        results = [evaluate_case(scenario) for scenario in scenarios]
    summary = summarize(results)
    output = {
        "generated_at": datetime.now(UTC).isoformat(),
        "environment": {
            "os": platform.platform(),
            "python": platform.python_version(),
            "database": "SQLite in-memory",
            "scenario_clock": ANCHOR.isoformat(),
        },
        "summary": summary,
        "scenarios": results,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(output, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))
    for row in results:
        if not row["task_complete"] or row["unsupported_claims"]:
            print(
                f"{row['id']}: expected={row['expected']} actual={row['actual']} citation={row['citation_correct']} policy={row['policy_compliance']} unsupported={row['unsupported_claims']}"
            )
    return int(
        args.require_pass
        and (summary["task_complete"] != len(scenarios) or summary["unsupported_claims"] > 0)
    )


if __name__ == "__main__":
    raise SystemExit(main())
