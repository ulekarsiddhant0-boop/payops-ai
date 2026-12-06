import json
import logging
from datetime import UTC, datetime, timedelta
from time import perf_counter
from typing import Callable, Literal
from uuid import uuid4

from pydantic import BaseModel, Field, ValidationError

from .approvals import Proposal, create_approval
from .investigation_contracts import (
    DecisionEvent, Execution, FinalSelection, FinancialExposure, Hypothesis, InvestigationLimits, MetricWindow,
    ParsedObjective, ProviderDecision, ProviderTrace, Termination,
)
from .investigation_findings import Confidence, Finding
from .investigation_flow import InvestigationState, next_plan, observe, report_scope, validate_decision
from .investigation_objective import MUTATION_REQUEST, apply_model_objective, parse_objective
from .investigation_provider_control import ProviderControl
from .investigation_tools import Evidence, ToolArgs, ToolCall, ToolSession
from .providers import Provider, SimulatedProvider
from .workflow_store import WorkflowError, append_audit, now_utc

logger = logging.getLogger(__name__)
_ACTION_LABELS = {
    "request_clarification": "Ask for the missing investigation scope.",
    "abstain_due_to_insufficient_evidence": "Record which evidence was unavailable or inconclusive.",
    "finalize_investigation": "Summarize the findings supported by the observations.",
    "propose_resolution": "Send the evidence-backed proposal for human approval.",
}


def _observation_digest(item: Evidence):
    data = item.data
    return {"id": item.id, "tool": item.tool, **{
        key: data[key] for key in ("record", "found", "total_rows", "scope_date") if key in data
    }, "rows": data.get("rows", [])[:3]}


def _verify_final(value: FinalSelection, findings, choices):
    codes = value.finding_codes
    citations = value.evidence_ids
    if (
        not codes or value.lead_code not in codes or len(codes) != len(set(codes))
        or not set(codes).issubset(choices) or len(citations) != len(set(citations))
        or set(citations) != {reference for code in codes for reference in findings[code].evidence_ids}
    ):
        raise ValueError("provider_unverified_report")
    return [value.lead_code, *(code for code in codes if code != value.lead_code)]


class Report(BaseModel):
    id: str
    status: Literal["running", "completed", "failed"]
    question: str
    payment_id: str | None = None
    settlement_id: str | None = None
    prior_id: str | None = None
    scope_date: str | None = None
    objective: str
    provider: str
    confidence: Confidence = "insufficient_evidence"
    summary: str = "Gathering evidence for this investigation."
    findings: list[Finding] = Field(default_factory=list)
    evidence: list[Evidence] = Field(default_factory=list)
    tools: list[ToolCall] = Field(default_factory=list)
    provider_trace: list[ProviderTrace] = Field(default_factory=list)
    recommendations: list[str] = Field(default_factory=list)
    approval_id: str | None = None
    decisions: list[DecisionEvent] = Field(default_factory=list)
    hypotheses: list[Hypothesis] = Field(default_factory=list)
    available_tools: list[str] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)
    affected_transactions: list[str] = Field(default_factory=list)
    financial_exposure: FinancialExposure | None = None
    proposed_action: dict | None = None
    clarification_question: str | None = None
    termination_reason: Termination | None = None
    time_scope: MetricWindow | None = None
    comparison_window: MetricWindow | None = None
    execution: Execution = Field(default_factory=Execution)
    created_at: str
    completed_at: str | None = None


class Investigations:
    def __init__(self, db, finance, provider: Provider | None = None, *, tool_timeout=None, limits=None):
        self.db = db
        self.finance = finance
        self.provider = provider or SimulatedProvider()
        self.limits = limits or InvestigationLimits.from_environment()
        if tool_timeout is not None:
            self.limits = InvestigationLimits.model_validate({**self.limits.model_dump(), "tool_timeout": tool_timeout})

    def run(
        self,
        merchant,
        actor,
        question,
        payment_id=None,
        prior_id=None,
        progress: Callable[[dict], None] | None = None,
    ):
        if not isinstance(question, str) or not 3 <= len(question.strip()) <= 1200:
            raise WorkflowError(
                "invalid_question", "Enter an investigation question between 3 and 1,200 characters.", 422
            )
        if payment_id is not None and not isinstance(payment_id, str):
            raise WorkflowError("invalid_identifier", "Enter a valid payment identifier.", 422)
        question = question.strip()
        prior = self.get(merchant, prior_id) if prior_id else None
        if prior and prior["status"] != "completed":
            raise WorkflowError(
                "prior_investigation_incomplete", "Wait for the previous investigation to complete."
            )
        started = perf_counter()
        deadline = started + self.limits.total_timeout
        objective = parse_objective(question, payment_id, prior)
        try:
            args = ToolArgs(
                merchant=merchant,
                payment_id=objective.payment_id,
                settlement_id=objective.settlement_id,
                scope_date=objective.scope_date,
                window=objective.window,
                comparison_window=objective.comparison_window,
            )
        except ValidationError as exc:
            raise WorkflowError(
                "invalid_identifier", "Enter a valid payment or settlement identifier.", 422
            ) from exc
        report = Report(
            id=f"INV-{uuid4().hex}",
            status="running",
            question=question,
            payment_id=args.payment_id,
            settlement_id=args.settlement_id,
            prior_id=prior_id,
            objective=objective.name,
            scope_date=args.scope_date,
            time_scope=args.window,
            comparison_window=args.comparison_window,
            provider=self.provider.name,
            created_at=now_utc(),
        )
        simulated = self.provider.name == "simulated"
        state = InvestigationState(
            investigation_id=report.id, merchant=merchant, actor=actor, objective=objective,
            execution=Execution(
                remaining_steps=self.limits.max_steps,
                remaining_provider_calls=0 if simulated else self.limits.max_provider_calls,
                remaining_provider_tokens=None if simulated else self.limits.max_provider_tokens,
                model=getattr(self.provider, "model", None),
            ),
        )
        control = ProviderControl(self.provider, state, self.limits, deadline)
        session = ToolSession(self.finance, args, timeout=self.limits.tool_timeout, deadline=deadline)
        self._update_report(report, state, session, started)
        self._insert(merchant, actor, report)
        self._notify(progress, report, "started")
        blocked_mutation = bool(MUTATION_REQUEST.search(question))
        try:
            self._understand(state, control, question, prior)
            proposal = self._collect(report, state, session, control, started, progress, blocked_mutation)
            self._summarize(report, state, control, proposal, blocked_mutation)
            state.status = "completed"
            self._update_report(report, state, session, started)
            report.status = "completed"
            report.completed_at = now_utc()
            if not self._finish(merchant, actor, report, proposal):
                raise WorkflowError(
                    "investigation_interrupted", "This investigation was interrupted. Start a new one."
                )
        except Exception:
            self._update_report(report, state, session, started)
            report.status = "failed"
            report.summary = "The investigation encountered a service error. Retry to collect fresh evidence."
            report.completed_at = now_utc()
            report.approval_id = None
            self._finish(merchant, actor, report, None)
            self._notify(progress, report, "failed")
            raise
        self._notify(progress, report, "completed")
        return report.model_dump(mode="json")

    start = run

    def _understand(self, state, control, question, prior):
        if not control.modern:
            return
        objective = state.objective
        context = {
            "question": question,
            "allowed_objectives": objective.allowed,
            "available_entities": {"payment_id": objective.payment_id, "settlement_id": objective.settlement_id},
            "time_scope": objective.window.model_dump(mode="json") if objective.window else None,
            "comparison_requested": objective.compare,
            "default_metric": objective.metric,
            "previous_objective": prior.get("objective") if prior else None,
        }
        parsed = control.structured(
            "objective", context, ParsedObjective, lambda choice: apply_model_objective(objective, choice),
        )
        if parsed is not None:
            state.objective = parsed

    def _collect(self, report, state, session, control, started, progress, blocked_mutation):
        chosen_proposal = None
        allow_proposal = not blocked_mutation
        for step in range(1, self.limits.max_steps + 1):
            if perf_counter() >= control.deadline:
                state.termination_reason = "investigation_timeout"
                break
            observe(state, session, allow_proposal=allow_proposal)
            plan = next_plan(state)
            state.available_tools = [option.name for option in plan.options]
            state.unresolved = [option.purpose for option in plan.options]
            action, option, evidence_ids, source = self._decide(state, plan, control)
            if perf_counter() >= control.deadline:
                state.termination_reason = "investigation_timeout"
                break
            event = DecisionEvent(
                step=step, action=action, tool=option.name if option else None,
                arguments=option.arguments if option else {},
                purpose=option.purpose if option else _ACTION_LABELS[action],
                evidence_ids=evidence_ids, source=source,
            )
            state.execution.steps = step
            state.execution.remaining_steps = self.limits.max_steps - step
            state.decisions.append(event)
            self._update_report(report, state, session, started)
            self._checkpoint(state.merchant, state.actor, report, [], decision=event)
            self._notify(progress, report, "decision", decision=event)
            if not option:
                state.termination_reason = {
                    "request_clarification": "clarification_required",
                    "abstain_due_to_insufficient_evidence": (
                        "provider_unavailable" if control.network_unavailable else "insufficient_evidence"
                    ),
                    "finalize_investigation": "sufficient_evidence",
                    "propose_resolution": "sufficient_evidence",
                }[action]
                if action == "propose_resolution":
                    chosen_proposal = state.proposed_action
                break
            offset = len(session.calls)
            session.invoke(option.name, option.arguments)
            observe(state, session, allow_proposal=allow_proposal)
            self._update_report(report, state, session, started)
            self._checkpoint(state.merchant, state.actor, report, session.calls[offset:])
            self._notify(progress, report, "tool_completed", report.tools[-1])
        else:
            state.termination_reason = "investigation_timeout" if perf_counter() >= control.deadline else "step_budget_exhausted"
        if blocked_mutation and state.termination_reason not in {"investigation_timeout", "step_budget_exhausted"}:
            state.termination_reason = "policy_violation"
        if state.termination_reason in {"step_budget_exhausted", "investigation_timeout"}:
            pending = next_plan(state)
            state.available_tools = [option.name for option in pending.options]
            state.unresolved = [option.purpose for option in pending.options]
        else:
            state.available_tools = []
        return chosen_proposal

    def _decide(self, state, plan, control):
        default = plan.options[0] if plan.options else None
        if default:
            contextual_ids = list(default.evidence_ids)
        elif state.proposed_action:
            contextual_ids = state.proposed_action.evidence_ids
        elif state.validated_findings:
            contextual_ids = list(dict.fromkeys(
                reference for finding in state.validated_findings for reference in finding.evidence_ids
            ))[:12]
        else:
            contextual_ids = state.evidence_ids[-3:]
        if default and default.name == "get_payment":
            return "execute_tool", default, contextual_ids, "policy"
        if control.modern:
            context = {
                **plan.provider_context(),
                "objective": state.objective.name,
                "metric": state.objective.metric,
                "observations": [_observation_digest(item) for item in state.evidence],
                "tool_failures": [{"tool": call.tool, "error": call.error} for call in state.tools if call.error],
                "available_evidence_ids": state.evidence_ids,
                "unresolved": state.unresolved,
                "remaining_steps": state.execution.remaining_steps,
            }
            selection = control.structured(
                "decision", context, ProviderDecision, lambda choice: (choice, validate_decision(state, plan, choice)),
            )
            if selection is not None:
                choice, option = selection
                return choice.action, option, choice.evidence_ids or contextual_ids, "provider"
        elif plan.options and self.provider.name != "simulated":
            selected = control.legacy(
                "plan", [option.name for option in plan.options],
                {"observations": [_observation_digest(item) for item in state.evidence]},
            )
            if selected:
                option = next(option for option in plan.options if option.name == selected[0])
                return "execute_tool", option, list(option.evidence_ids), "provider"
        source = "simulated" if self.provider.name == "simulated" else "fallback"
        return plan.actions[0], default, contextual_ids, source

    def _summarize(self, report, state, control, proposal, blocked_mutation):
        by_code = {finding.code: finding for finding in state.validated_findings}
        priorities = {
            "payment_investigation": ["conflicting_payment_state", "gateway_timeout", "gateway_unavailable", "processor_unavailable"],
            "webhook_investigation": ["duplicate_webhook", "out_of_order_events", "conflicting_payment_state"],
            "payment_reconciliation": ["conflicting_payment_state", "delayed_settlement", "failed_settlement"],
            "refund_investigation": ["refund_mismatch", "conflicting_payment_state"],
        }.get(state.objective.name, [])
        default = list(dict.fromkeys([code for code in priorities if code in by_code] + list(by_code)))
        ranking = []
        if default and state.termination_reason not in {"investigation_timeout", "step_budget_exhausted"}:
            choices = default[:12]
            context = {
                "objective": state.objective.name,
                "findings": [
                    {"code": code, "status": by_code[code].status, "evidence_ids": by_code[code].evidence_ids}
                    for code in choices
                ],
            }
            if control.modern:
                ranking = control.structured("final", context, FinalSelection, lambda value: _verify_final(value, by_code, choices)) or []
            else:
                ranking = control.legacy("rank", choices, context) or []
        report.findings = [by_code[code] for code in dict.fromkeys(ranking + default)]
        if report.findings:
            main = report.findings[0]
            report.confidence, report.summary = main.status, main.statement
        else:
            report.summary = "The investigation could not collect enough evidence. Review the tool activity and retry when the sources are available."
        if state.termination_reason == "clarification_required":
            report.clarification_question = "Which payment, settlement, or merchant metric would you like me to investigate?"
            report.summary = report.clarification_question
        if state.termination_reason == "investigation_timeout":
            report.summary = "The investigation reached its time limit. " + report.summary
        elif state.termination_reason == "step_budget_exhausted":
            report.summary = "The investigation reached its decision limit. " + report.summary
        if proposal:
            report.proposed_action = proposal.model_dump(exclude={"target_snapshot"})
            report.recommendations = [proposal.reason, "Review the proposed action in the Approval Center."]
        elif blocked_mutation:
            report.recommendations = ["Submit any corrective action through the supported approval workflow after reviewing the evidence."]
        elif report.confidence == "insufficient_evidence":
            report.recommendations = ["Collect the missing records or rerun the investigation when its evidence sources are available."]
        else:
            report.recommendations = ["Review the linked evidence before making an operational decision."]

    @staticmethod
    def _update_report(report, state, session, started):
        report.objective = state.objective.name
        report.payment_id = session.args.payment_id
        report.evidence = state.evidence
        report.tools = state.tools
        report.decisions = state.decisions
        report.hypotheses = state.hypotheses
        report.provider_trace = state.provider_trace
        report.available_tools = state.available_tools
        report.termination_reason = state.termination_reason
        failures = [f"{call.tool.replace('_', ' ')} could not return evidence." for call in state.tools if call.error]
        missing = [item for hypothesis in state.hypotheses for item in hypothesis.missing_information]
        report.missing_information = list(dict.fromkeys(state.unresolved + failures + missing))
        report.affected_transactions, report.financial_exposure = report_scope(state)
        state.execution.elapsed_ms = round((perf_counter() - started) * 1000)
        report.execution = state.execution


    def _insert(self, merchant, actor, report):
        with self.db.transaction() as conn:
            conn.execute(
                """INSERT INTO investigations (id, merchant_id, actor, question, payment_id, prior_id,
                   objective, provider, status, report_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    report.id,
                    merchant,
                    actor,
                    report.question,
                    report.payment_id,
                    report.prior_id,
                    report.objective,
                    report.provider,
                    report.status,
                    report.model_dump_json(),
                    report.created_at,
                ),
            )
            append_audit(
                conn,
                merchant,
                "investigation_started",
                "investigation",
                report.id,
                actor,
                {"objective": report.objective, "payment_id": report.payment_id},
                stamp=report.created_at,
            )

    def _checkpoint(self, merchant, actor, report, calls, *, decision=None):
        with self.db.transaction() as conn:
            updated = conn.execute(
                """UPDATE investigations SET payment_id = ?, objective = ?, report_json = ?
                   WHERE merchant_id = ? AND id = ? AND status = 'running'""",
                (report.payment_id, report.objective, report.model_dump_json(), merchant, report.id),
            )
            if updated.rowcount != 1:
                raise WorkflowError(
                    "investigation_interrupted", "This investigation was interrupted. Start a new one."
                )
            if decision is not None:
                append_audit(
                    conn, merchant, "investigation_decision", "investigation", report.id,
                    actor, decision.model_dump(mode="json"),
                )
            for call in calls:
                append_audit(
                    conn,
                    merchant,
                    "investigation_tool_called",
                    "investigation",
                    report.id,
                    actor,
                    call.model_dump(mode="json"),
                )

    def _finish(self, merchant, actor, report, proposal: Proposal | None):
        with self.db.transaction() as conn:
            claimed = conn.execute(
                """UPDATE investigations SET payment_id = ?, objective = ?, status = ?, completed_at = ?
                   WHERE merchant_id = ? AND id = ? AND status = 'running'""",
                (report.payment_id, report.objective, report.status, report.completed_at, merchant, report.id),
            )
            if claimed.rowcount != 1:
                return False
            if proposal:
                report.approval_id = create_approval(
                    conn, merchant, report.id, actor, proposal, report.completed_at
                )
            conn.execute(
                "UPDATE investigations SET report_json = ? WHERE merchant_id = ? AND id = ?",
                (report.model_dump_json(), merchant, report.id),
            )
            append_audit(
                conn,
                merchant,
                f"investigation_{report.status}",
                "investigation",
                report.id,
                actor,
                {
                    "confidence": report.confidence,
                    "tool_calls": len(report.tools),
                    "approval_id": report.approval_id,
                },
                stamp=report.completed_at,
            )
        return True

    def expire_interrupted(self, *, age_seconds=300, limit=250):
        cutoff = (datetime.now(UTC) - timedelta(seconds=max(1, age_seconds))).isoformat(
            timespec="microseconds"
        )
        completed_at = now_utc()
        with self.db.transaction() as conn:
            rows = conn.execute(
                """SELECT merchant_id, report_json FROM investigations WHERE status = 'running' AND created_at <= ?
                   ORDER BY created_at, id LIMIT ?""",
                (cutoff, min(max(1, limit), 1000)),
            ).fetchall()
            recovered = 0
            for row in rows:
                report = Report.model_validate_json(row["report_json"])
                report.status = "failed"
                report.completed_at = completed_at
                report.termination_reason = "interrupted"
                report.summary = "The investigation stopped before completion. Start a new investigation to collect fresh evidence."
                result = conn.execute(
                    """UPDATE investigations SET status = 'failed', completed_at = ?, report_json = ?
                       WHERE merchant_id = ? AND id = ? AND status = 'running'""",
                    (completed_at, report.model_dump_json(), row["merchant_id"], report.id),
                )
                if result.rowcount == 1:
                    append_audit(
                        conn,
                        row["merchant_id"],
                        "investigation_interrupted",
                        "investigation",
                        report.id,
                        "system",
                        {"tool_calls": len(report.tools)},
                        stamp=completed_at,
                    )
                    recovered += 1
        return recovered

    @staticmethod
    def _notify(progress, report, stage, call=None, *, decision=None):
        if progress:
            payload = {"id": report.id, "status": report.status, "stage": stage, "objective": report.objective}
            if report.termination_reason:
                payload["termination_reason"] = report.termination_reason
            if call:
                payload["tool"] = call.model_dump(mode="json")
            if decision:
                payload["decision"] = decision.model_dump(mode="json")
            try:
                progress(payload)
            except Exception as exc:
                logger.warning("investigation progress listener failed exception=%s", type(exc).__name__)

    def get(self, merchant, investigation_id):
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT report_json FROM investigations WHERE merchant_id = ? AND id = ?",
                (merchant, investigation_id),
            ).fetchone()
        if row is None:
            raise WorkflowError("investigation_not_found", "Investigation not found in this workspace.", 404)
        return json.loads(row["report_json"])

    def list(self, merchant, limit=25, offset=0):
        with self.db.connect() as conn:
            rows = conn.execute(
                """SELECT report_json FROM investigations WHERE merchant_id = ?
                   ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?""",
                (merchant, min(max(limit, 1), 100), max(offset, 0)),
            ).fetchall()
        return [json.loads(row["report_json"]) for row in rows]

    def recent_failure_count(self, merchant):
        with self.db.connect() as conn:
            return conn.execute(
                """SELECT COUNT(*) AS total FROM (
                    SELECT status FROM investigations WHERE merchant_id = ?
                    ORDER BY created_at DESC, id DESC LIMIT 25
                ) AS recent WHERE status = 'failed'""",
                (merchant,),
            ).fetchone()["total"]


Investigation = Investigations
