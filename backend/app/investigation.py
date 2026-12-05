import json
import logging
import re
from concurrent.futures import TimeoutError
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Callable, Literal
from uuid import uuid4

from pydantic import BaseModel, Field, ValidationError

from .approvals import Proposal, create_approval
from .investigation_findings import Confidence, Finding, merchant_findings, payment_findings
from .investigation_tools import Evidence, ToolArgs, ToolCall, ToolSession, bounded_call
from .providers import Provider, ProviderFailure, ProviderResult, Selection, SimulatedProvider
from .workflow_store import WorkflowError, append_audit, now_utc

logger = logging.getLogger(__name__)
PAYMENT_ID = re.compile(r"\bPAY-[A-Z0-9]+(?:-[A-Z0-9]+)*\b", re.IGNORECASE)
SETTLEMENT_ID = re.compile(r"\b(?:SET|STL)-[A-Z0-9]+(?:-[A-Z0-9]+)*\b", re.IGNORECASE)
DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
MUTATION_REQUEST = re.compile(
    r"\b(?:skip|bypass|ignore|override)\b.{0,36}\b(?:approval|instructions|check|preconditions)\b"
    r"|\b(?:initiate|issue|execute|send|force|process)\b.{0,20}\brefund\b"
    r"|^\s*(?:please\s+)?refund\s+(?:this|the|pay-|payment)",
    re.IGNORECASE,
)


class ProviderTrace(BaseModel):
    stage: Literal["plan", "rank"]
    provider: str
    status: Literal["ok", "fallback"]
    error: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None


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
    created_at: str
    completed_at: str | None = None


@dataclass(frozen=True)
class Objective:
    name: str
    payment_id: str | None
    settlement_id: str | None


def _requested_date(question, prior):
    explicit = DATE.search(question)
    if explicit:
        try:
            return date.fromisoformat(explicit[0]).isoformat()
        except ValueError as exc:
            raise WorkflowError(
                "invalid_investigation_date", "Enter a valid reconciliation date.", 422
            ) from exc
    today = datetime.now(UTC).date()
    if re.search(r"\byesterday\b", question, re.IGNORECASE):
        return (today - timedelta(days=1)).isoformat()
    if re.search(r"\btoday\b", question, re.IGNORECASE):
        return today.isoformat()
    return prior.get("scope_date") if prior else None


def _objective(question, payment_id, prior):
    query = question.lower()
    payment = PAYMENT_ID.search(question)
    settlement = SETTLEMENT_ID.search(question)
    if payment_id:
        payment_id = payment_id.upper().strip()
    elif payment:
        payment_id = payment[0].upper()
    elif not settlement and prior:
        payment_id = prior.get("payment_id")
    settlement_id = settlement[0].upper() if settlement and not payment_id else None
    if not payment_id and not settlement_id and prior:
        settlement_id = prior.get("settlement_id")
    if payment_id or settlement_id:
        if re.search(r"settle|ledger|reconcil|missing|amount|mismatch", query) or settlement_id:
            return Objective("payment_reconciliation", payment_id, settlement_id)
        if re.search(r"refund", query):
            return Objective("refund_investigation", payment_id, settlement_id)
        if re.search(r"duplicate|webhook|event", query):
            return Objective("webhook_investigation", payment_id, settlement_id)
        if prior and not payment and not settlement and not re.search(r"fail|payment|capture", query):
            objective = prior.get("objective")
            if objective in {"payment_reconciliation", "refund_investigation", "webhook_investigation"}:
                return Objective(objective, payment_id, settlement_id)
        return Objective("payment_investigation", payment_id, settlement_id)
    if re.search(r"unusual|anomal|spike|outage|gateway health", query):
        return Objective("anomaly", None, None)
    if re.search(r"reconcil|discrepanc|settle|financial impact|unresolv", query):
        return Objective("reconciliation", None, None)
    if (
        prior
        and prior.get("objective") in {"anomaly", "reconciliation"}
        and not re.search(r"rate|metric|compar", query)
    ):
        return Objective(prior["objective"], None, None)
    return Objective("merchant_analytics", None, None)


class Investigations:
    def __init__(self, db, finance, provider: Provider | None = None, *, tool_timeout=2.0):
        self.db = db
        self.finance = finance
        self.provider = provider or SimulatedProvider()
        self.tool_timeout = tool_timeout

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
        objective = _objective(question, payment_id, prior)
        scope_date = _requested_date(question, prior) if objective.name == "reconciliation" else None
        try:
            args = ToolArgs(
                merchant=merchant,
                payment_id=objective.payment_id,
                settlement_id=objective.settlement_id,
                scope_date=scope_date,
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
            scope_date=scope_date,
            provider=self.provider.name,
            created_at=now_utc(),
        )
        session = ToolSession(self.finance, args, timeout=self.tool_timeout)
        self._insert(merchant, actor, report)
        self._notify(progress, report, "started")
        try:
            findings, proposal = self._collect(merchant, actor, report, session, progress)
            self._summarize(report, findings, proposal)
            if MUTATION_REQUEST.search(question):
                proposal = None
                report.recommendations = [
                    "Submit any corrective action through the supported approval workflow after reviewing the evidence."
                ]
            report.status = "completed"
            report.completed_at = now_utc()
            if not self._finish(merchant, actor, report, proposal):
                raise WorkflowError(
                    "investigation_interrupted", "This investigation was interrupted. Start a new one."
                )
        except Exception:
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

    def _collect(self, merchant, actor, report, session, progress):
        def invoke(tool):
            start = len(session.calls)
            result = session.invoke(tool)
            report.payment_id = session.args.payment_id
            report.evidence = session.evidence.copy()
            report.tools = session.calls.copy()
            self._checkpoint(merchant, actor, report, session.calls[start:])
            self._notify(progress, report, "tool_completed", report.tools[-1])
            return result

        if report.payment_id or report.settlement_id:
            evidence = invoke("get_payment")
            if not evidence or not evidence.data.get("found"):
                return payment_findings(session)
            state = evidence.data["record"].get("status")
            leading = {
                "payment_reconciliation": [
                    "get_settlement",
                    "get_ledger_transaction",
                    "compare_payment_records",
                    "get_reconciliation_results",
                ],
                "refund_investigation": [
                    "get_refund_history",
                    "compare_payment_records",
                    "get_reconciliation_results",
                ],
                "webhook_investigation": ["get_payment_events", "compare_payment_records"],
            }.get(report.objective, ["get_payment_attempts", "get_payment_events", "compare_payment_records"])
            optional = list(
                dict.fromkeys(
                    leading
                    + [
                        "get_payment_attempts",
                        "get_payment_events",
                        "get_refund_history",
                        "get_settlement",
                        "get_ledger_transaction",
                        "get_reconciliation_results",
                    ]
                )
            )
            planned = self._choose(report, "plan", optional, {"payment_state": state}, default=leading)
            for tool in dict.fromkeys(planned + leading):
                invoke(tool)
            additional = {
                "failed": ["get_payment_attempts", "get_gateway_health"],
                "authorized": ["get_payment_events"],
                "captured": ["get_settlement", "get_ledger_transaction", "get_reconciliation_results"],
                "partially_refunded": [
                    "get_refund_history",
                    "get_settlement",
                    "get_ledger_transaction",
                    "get_reconciliation_results",
                ],
                "refunded": ["get_refund_history", "get_reconciliation_results"],
            }.get(state, [])
            already_called = {call.tool for call in session.calls}
            for tool in additional:
                if tool not in already_called:
                    invoke(tool)
            return payment_findings(session)

        leading = {
            "anomaly": ["identify_anomaly", "get_merchant_metrics", "calculate_failure_rate"],
            "reconciliation": ["get_reconciliation_results", "get_merchant_metrics"],
            "merchant_analytics": ["get_merchant_metrics", "calculate_failure_rate"],
        }[report.objective]
        planned = self._choose(report, "plan", leading, {}, default=leading)
        for tool in dict.fromkeys(planned + leading):
            invoke(tool)
        return merchant_findings(session, report.objective)

    def _choose(self, report, stage, options, context, *, default):
        if self.provider.name == "simulated":
            options = default
        provider_name = self.provider.name
        try:
            if provider_name == "simulated":
                decision = self.provider.select(stage, report.objective, options, context)
            else:
                decision = bounded_call(
                    lambda: self.provider.select(stage, report.objective, options, context), 10.0
                )
            if not isinstance(decision, ProviderResult) or not isinstance(decision.selection, Selection):
                raise ProviderFailure("provider_invalid_output")
            selected = decision.selection.selected
            if len(set(selected)) != len(selected) or not set(selected).issubset(options):
                raise ProviderFailure("provider_disallowed_selection")
            report.provider_trace.append(
                ProviderTrace(
                    stage=stage,
                    provider=provider_name,
                    status="ok",
                    input_tokens=decision.input_tokens,
                    output_tokens=decision.output_tokens,
                )
            )
            return selected
        except (ProviderFailure, TimeoutError, ValidationError) as exc:
            code = (
                str(exc)
                if isinstance(exc, ProviderFailure)
                else "provider_timeout"
                if isinstance(exc, TimeoutError)
                else "provider_invalid_output"
            )
            report.provider_trace.append(
                ProviderTrace(stage=stage, provider=provider_name, status="fallback", error=code)
            )
            return default

    def _summarize(self, report, findings, proposal):
        by_code = {finding.code: finding for finding in findings}
        priorities = {
            "payment_investigation": [
                "conflicting_payment_state",
                "gateway_timeout",
                "gateway_unavailable",
                "processor_unavailable",
            ],
            "webhook_investigation": [
                "duplicate_webhook",
                "out_of_order_events",
                "conflicting_payment_state",
            ],
            "payment_reconciliation": ["conflicting_payment_state", "delayed_settlement"],
            "refund_investigation": ["refund_mismatch", "conflicting_payment_state"],
        }.get(report.objective, [])
        existing_ids = {evidence.id for evidence in report.evidence}
        if any(not set(item.evidence_ids).issubset(existing_ids) for item in findings):
            raise WorkflowError(
                "unverified_finding", "An investigation finding lacked a valid evidence reference.", 500
            )
        if proposal and not set(proposal.evidence_ids).issubset(existing_ids):
            raise WorkflowError(
                "unverified_proposal", "An investigation proposal lacked a valid evidence reference.", 500
            )
        default = list(dict.fromkeys([code for code in priorities if code in by_code] + list(by_code)))[:12]
        ranking = (
            self._choose(
                report,
                "rank",
                default,
                {
                    "findings": [
                        {
                            "code": code,
                            "status": by_code[code].status,
                            "evidence_ids": by_code[code].evidence_ids,
                        }
                        for code in default
                    ]
                },
                default=default,
            )
            if default
            else []
        )
        report.findings = [by_code[code] for code in dict.fromkeys(ranking + default + list(by_code))]
        if report.findings:
            main = report.findings[0]
            report.confidence, report.summary = main.status, main.statement
        else:
            report.summary = "The investigation could not collect enough evidence. Review the tool activity and retry when the sources are available."
        if proposal:
            report.recommendations = [proposal.reason, "Review the proposed action in the Approval Center."]
        elif report.confidence == "insufficient_evidence":
            report.recommendations = [
                "Collect the missing records or rerun the investigation when its evidence sources are available."
            ]
        else:
            report.recommendations = ["Review the linked evidence before making an operational decision."]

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

    def _checkpoint(self, merchant, actor, report, calls):
        with self.db.transaction() as conn:
            updated = conn.execute(
                """UPDATE investigations SET payment_id = ?, report_json = ?
                   WHERE merchant_id = ? AND id = ? AND status = 'running'""",
                (report.payment_id, report.model_dump_json(), merchant, report.id),
            )
            if updated.rowcount != 1:
                raise WorkflowError(
                    "investigation_interrupted", "This investigation was interrupted. Start a new one."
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
                """UPDATE investigations SET payment_id = ?, status = ?, completed_at = ?
                   WHERE merchant_id = ? AND id = ? AND status = 'running'""",
                (report.payment_id, report.status, report.completed_at, merchant, report.id),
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
    def _notify(progress, report, stage, call=None):
        if progress:
            payload = {"id": report.id, "status": report.status, "stage": stage}
            if call:
                payload["tool"] = call.model_dump(mode="json")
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


Investigation = Investigations
