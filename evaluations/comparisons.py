"""Fixed multi-source comparators use the same factual validators as the application."""

from time import perf_counter

from app.db import Database
from app.finance import Finance
from app.investigation_findings import merchant_findings, payment_findings
from app.investigation_objective import parse_objective
from app.investigation_tools import ToolArgs, ToolSession
from app.providers import ProviderFailure
from fixtures import configure_behavior, prepare


PAYMENT_READS = (
    "get_payment_attempts", "get_payment_events", "get_refund_history", "get_settlement",
    "get_ledger_transaction", "compare_payment_records", "get_reconciliation_results",
)
WORKSPACE_READS = {
    "anomaly": ("identify_anomaly", "get_merchant_metrics", "calculate_failure_rate"),
    "reconciliation": ("get_reconciliation_results", "get_merchant_metrics"),
    "merchant_analytics": ("calculate_failure_rate", "get_merchant_metrics"),
}
LEAD = {
    "payment_investigation": ("conflicting_payment_state", "gateway_timeout", "gateway_unavailable"),
    "webhook_investigation": ("duplicate_webhook", "out_of_order_events", "conflicting_payment_state"),
    "payment_reconciliation": ("conflicting_payment_state", "delayed_settlement"),
    "refund_investigation": ("refund_mismatch", "conflicting_payment_state"),
}


def comparison_runs(scenario, prior, hosted=None):
    db = Database(":memory:")
    db.initialize()
    finance = Finance(db)
    behavior = scenario.get("behavior")
    try:
        merchant = prepare(db, finance, scenario["fixture"], scenario.get("mutation"), behavior)
        configure_behavior(finance, behavior)
        start = perf_counter()
        objective = parse_objective(scenario["question"], scenario.get("payment_id"), prior)
        tools = ToolSession(
            finance, ToolArgs(merchant=merchant, payment_id=objective.payment_id, settlement_id=objective.settlement_id,
                              scope_date=objective.scope_date, window=objective.window,
                              comparison_window=objective.comparison_window),
            timeout=0.008 if behavior == "slow" else 2.0,
        )
        if objective.ambiguous:
            findings = []
        elif objective.payment_id or objective.settlement_id:
            tools.invoke("get_payment")
            if tools.payment:
                for tool in PAYMENT_READS:
                    tools.invoke(tool)
            findings, _ = payment_findings(tools)
        else:
            reads = WORKSPACE_READS.get(objective.name, ())
            if objective.window and objective.metric in {"payment_methods", "settlement_delays", "failure_rate"}:
                window_read = {"payment_methods": "get_payment_method_metrics",
                               "settlement_delays": "get_settlement_delay_metrics",
                               "failure_rate": "get_failure_rate_by_window"}[objective.metric]
                reads = (window_read, *reads)
            for tool in reads:
                tools.invoke(tool)
            findings, _ = merchant_findings(tools, objective.name)
        by_code = {finding.code: finding for finding in findings}
        ordered = list(dict.fromkeys(code for code in (*LEAD.get(objective.name, ()), *by_code)
                                     if code in by_code))
        result = {"multisource": ordered[0] if ordered else None,
                  "multisource_ms": round(1000 * (perf_counter() - start), 3),
                  "multisource_tools": len(tools.calls)}
        if hosted is not None:
            started = perf_counter()
            try:
                selected = hosted.select("rank", objective.name, [*ordered[:11], "abstain"], {
                    "question": scenario["question"][:1000],
                    "findings": [by_code[code].model_dump(mode="json") for code in ordered[:11]],
                    "evidence": [
                        {"id": item.id, "tool": item.tool, "rows": item.data.get("rows", [])[:2],
                         "record": item.data.get("record")} for item in tools.evidence[:8]
                    ],
                })
                first = next(iter(selected.selection.selected), "abstain")
                result.update(single_pass=None if first == "abstain" else first, single_pass_error=None,
                              single_pass_input_tokens=selected.input_tokens,
                              single_pass_output_tokens=selected.output_tokens)
            except ProviderFailure as exc:
                result.update(single_pass=None, single_pass_error=exc.code,
                              single_pass_input_tokens=exc.input_tokens,
                              single_pass_output_tokens=exc.output_tokens)
            result["single_pass_ms"] = round(1000 * (perf_counter() - started), 3)
        return result
    finally:
        db.close()
