from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel, Field

from .approvals import Proposal
from .domain import GATEWAYS
from .investigation_contracts import (
    Action, DecisionEvent, Execution, FinancialExposure, Hypothesis, ProviderDecision, ProviderTrace, Termination,
)
from .investigation_findings import Finding, merchant_findings, payment_findings
from .investigation_objective import Objective
from .investigation_tools import TOOL_REGISTRY, Evidence, ToolCall, ToolName

GATEWAY_ERRORS = {"gateway_timeout", "gateway_unavailable", "processor_unavailable"}
CAPTURED = {"captured", "partially_refunded", "refunded"}


class InvestigationState(BaseModel):
    investigation_id: str
    merchant: str
    actor: str
    objective: Objective
    evidence: list[Evidence] = Field(default_factory=list)
    tools: list[ToolCall] = Field(default_factory=list)
    available_tools: list[ToolName] = Field(default_factory=list)
    decisions: list[DecisionEvent] = Field(default_factory=list)
    hypotheses: list[Hypothesis] = Field(default_factory=list)
    unresolved: list[str] = Field(default_factory=list)
    candidate_findings: list[Finding] = Field(default_factory=list)
    validated_findings: list[Finding] = Field(default_factory=list)
    proposed_action: Proposal | None = None
    execution: Execution = Field(default_factory=Execution)
    provider_trace: list[ProviderTrace] = Field(default_factory=list)
    status: Literal["running", "completed", "failed"] = "running"
    termination_reason: Termination | None = None

    def observation(self, tool):
        return next((item for item in self.evidence if item.tool == tool), None)

    def data(self, tool):
        evidence = self.observation(tool)
        return evidence.data if evidence else {}

    @property
    def evidence_ids(self):
        return [evidence.id for evidence in self.evidence]


@dataclass(frozen=True)
class ToolOption:
    name: ToolName
    purpose: str
    arguments: dict[str, str] = field(default_factory=dict)
    evidence_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class Plan:
    options: tuple[ToolOption, ...] = ()
    actions: tuple[Action, ...] = ("abstain_due_to_insufficient_evidence",)

    def provider_context(self):
        return {
            "allowed_actions": list(self.actions),
            "allowed_tools": {
                option.name: {"purpose": option.purpose, "arguments": option.arguments}
                for option in self.options
            },
        }


def next_plan(state: InvestigationState) -> Plan:
    objective = state.objective
    if objective.ambiguous:
        return Plan(actions=("request_clarification",))
    seen = {call.tool for call in state.tools}

    def options(*names, causes=()):
        evidence_ids = tuple(
            item.id for tool in causes if (item := state.observation(tool))
        )
        record = state.data("get_payment").get("record") or {}
        return tuple(
            ToolOption(name, TOOL_REGISTRY[name].description,
                       {"gateway_id": record["gateway"]} if name in {"get_gateway_health", "get_related_incidents"} else {},
                       evidence_ids)
            for name in names if name not in seen
        )

    def offer(*names, causes=()):
        pending = options(*names, causes=causes)
        return Plan(pending, ("execute_tool",)) if pending else None

    if not (objective.payment_id or objective.settlement_id):
        if objective.name == "anomaly":
            current = offer("identify_anomaly")
        elif objective.name == "reconciliation":
            current = offer("get_reconciliation_results")
        elif objective.metric == "payment_methods":
            current = offer("get_payment_method_metrics")
        elif objective.metric == "settlement_delays":
            current = offer("get_settlement_delay_metrics")
        else:
            current = offer("calculate_failure_rate", "get_merchant_metrics") if not seen else None
            if not current and objective.window:
                current = offer("get_failure_rate_by_window", causes=("calculate_failure_rate", "get_merchant_metrics"))
            if not current and not state.candidate_findings:
                current = offer("calculate_failure_rate", "get_merchant_metrics")
        return current or _terminal(state)

    if "get_payment" not in seen:
        return offer("get_payment")
    record = state.data("get_payment").get("record")
    if not record:
        return _terminal(state)
    status = record.get("status")
    provider = state.data("compare_payment_records").get("rows", [])
    conflict = any(row.get("status") != status for row in provider)
    if objective.name == "webhook_investigation":
        current = offer("get_payment_events", causes=("get_payment",))
        if current:
            return current
        if any(item.code in {"duplicate_webhook", "out_of_order_events"} for item in state.candidate_findings):
            return _terminal(state)

    if objective.name == "refund_investigation":
        current = offer("get_refund_history", "compare_payment_records", causes=("get_payment",))
        if current:
            return current
        if any(row.get("refunded_minor") != record.get("refunded_minor") for row in provider):
            return offer("get_reconciliation_results", causes=("compare_payment_records", "get_refund_history")) or _terminal(state)

    if status == "failed":
        current = offer("get_payment_attempts", "compare_payment_records", causes=("get_payment",))
        if current:
            return current
        attempts = state.data("get_payment_attempts").get("rows", [])
        failed = [row for row in attempts if row.get("status") == "failed"]
        known_error = failed[-1].get("error_code") if failed else None
        if conflict or not known_error or known_error == "unrecognized":
            current = offer("get_payment_events", causes=("compare_payment_records", "get_payment_attempts"))
            if current:
                return current
        if conflict:
            return offer("get_reconciliation_results", causes=("compare_payment_records",)) or _terminal(state)
        if (known_error in GATEWAY_ERRORS or objective.related_requested) and record.get("gateway") in GATEWAYS:
            current = offer("get_gateway_health", causes=("get_payment_attempts",))
            if not current:
                signal = (state.data("get_gateway_health").get("record") or {}).get("signal")
                if signal == "elevated" or objective.related_requested:
                    current = offer("get_related_incidents", causes=("get_gateway_health",))
            if current:
                return current
        return _terminal(state)

    if status in CAPTURED or objective.name == "payment_reconciliation":
        settlement = state.data("get_settlement").get("rows", [])
        if "get_settlement" not in seen:
            return offer("get_settlement", "compare_payment_records", causes=("get_payment",))
        if not settlement and status in CAPTURED:
            current = offer("get_reconciliation_results", causes=("get_settlement",))
            if current:
                return current
            if any(item.code == "missing_settlement" for item in state.candidate_findings):
                return offer("get_ledger_transaction", causes=("get_reconciliation_results",)) or _terminal(state)
        current = offer("get_ledger_transaction", "compare_payment_records", causes=("get_settlement",))
        if current:
            return current
        if status == "partially_refunded" and objective.name == "refund_investigation":
            current = offer("get_refund_history", causes=("compare_payment_records",))
            if current:
                return current
        return offer("get_reconciliation_results", causes=("get_ledger_transaction", "compare_payment_records")) or _terminal(state)

    current = offer("compare_payment_records", causes=("get_payment",))
    if not current and (conflict or status == "created"):
        current = offer("get_payment_events", causes=("compare_payment_records",))
    return current or _terminal(state)


def _terminal(state):
    if state.proposed_action:
        return Plan(actions=("propose_resolution", "finalize_investigation"))
    if any(finding.status != "insufficient_evidence" for finding in state.candidate_findings):
        return Plan(actions=("finalize_investigation",))
    return Plan()


def validate_decision(state, plan, decision: ProviderDecision):
    if len(set(decision.evidence_ids)) != len(decision.evidence_ids) or not set(decision.evidence_ids).issubset(state.evidence_ids):
        raise ValueError("provider_unknown_evidence")
    if decision.action not in plan.actions:
        raise ValueError("provider_disallowed_action")
    if decision.action == "execute_tool":
        option = next((option for option in plan.options if option.name == decision.tool), None)
        if option is None:
            latest_tools = {call.tool for call in state.tools}
            raise ValueError("duplicate_tool_call" if decision.tool in latest_tools else "provider_disallowed_selection")
        if decision.arguments.model_dump(exclude_none=True) != option.arguments:
            raise ValueError("provider_invalid_tool_arguments")
        return option
    if decision.tool is not None or decision.arguments.gateway_id is not None:
        raise ValueError("provider_unexpected_tool")
    return None


def observe(state, session, *, allow_proposal):
    state.evidence, state.tools = session.evidence.copy(), session.calls.copy()
    if state.objective.payment_id or state.objective.settlement_id:
        findings, proposal = payment_findings(session)
    else:
        findings, proposal = merchant_findings(session, state.objective.name)
    evidence_ids = set(state.evidence_ids)
    state.candidate_findings = findings
    state.validated_findings = [item for item in findings if set(item.evidence_ids).issubset(evidence_ids)]
    state.proposed_action = proposal if allow_proposal and proposal and set(proposal.evidence_ids).issubset(evidence_ids) else None
    state.hypotheses = hypotheses(state)


def hypotheses(state):
    values = {
        finding.code: Hypothesis(code=finding.code, status=finding.status, supporting_evidence_ids=finding.evidence_ids)
        for finding in state.validated_findings
    }
    payment, provider = state.observation("get_payment"), state.observation("compare_payment_records")
    internal = state.data("get_payment").get("record") or {}
    external = state.data("compare_payment_records").get("rows", [])
    if payment and provider and any(row.get("status") != internal.get("status") for row in external):
        values["payment_state_agreement"] = Hypothesis(
            code="payment_state_agreement", status="contradicted", contradicting_evidence_ids=[payment.id, provider.id],
        )
    ledger = state.observation("get_ledger_transaction")
    rows = state.data("get_ledger_transaction").get("rows", [])
    if payment and ledger and rows:
        observed = rows[0]
        amount = internal.get("amount_minor")
        if type(amount) is int and observed.get("debit_minor") == observed.get("credit_minor") == amount and observed.get("currency") == internal.get("currency"):
            values["ledger_discrepancy"] = Hypothesis(
                code="ledger_discrepancy", status="contradicted", contradicting_evidence_ids=[payment.id, ledger.id],
            )
    health = state.observation("get_gateway_health")
    related = state.observation("get_related_incidents")
    if health and (gateway := health.data.get("record")):
        signal = gateway["signal"]
        if signal == "normal":
            values["systemic_gateway_failure"] = Hypothesis(code="systemic_gateway_failure", status="contradicted",
                                                           contradicting_evidence_ids=[health.id])
        elif signal == "insufficient_samples" or not related:
            values["systemic_gateway_failure"] = Hypothesis(
                code="systemic_gateway_failure", status="insufficient_evidence", supporting_evidence_ids=[health.id],
                missing_information=["A comparable gateway sample and related incident records."],
            )
        elif related.data["rows"]:
            values["systemic_gateway_failure"] = Hypothesis(
                code="systemic_gateway_failure", status="probable", supporting_evidence_ids=[health.id, related.id],
                missing_information=["Provider incident confirmation."],
            )
    return list(values.values())


def report_scope(state):
    payment = state.data("get_payment").get("record") or {}
    ids = [payment["id"]] if payment.get("id") else []
    related = state.data("get_related_incidents").get("rows", [])
    ids += [row["id"] for row in related if row.get("id")]
    recon = state.observation("get_reconciliation_results")
    if not recon:
        return ids, None
    if recon.data.get("found") is False:
        return ids, None
    exposure = recon.data.get("record", {}).get("impact_by_currency", {}).copy()
    for item in recon.data.get("rows", []):
        currency, amount = item.get("currency"), item.get("impact_minor")
        if type(amount) is int and amount > 0 and isinstance(currency, str) and len(currency) == 3:
            exposure[currency] = max(exposure.get(currency, 0), amount)
    return ids, FinancialExposure(by_currency=exposure, evidence_ids=[recon.id])
