import logging
import re
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from threading import BoundedSemaphore
from time import perf_counter
from typing import Any, Literal

from pydantic import BaseModel, Field

from .domain import GATEWAYS

logger = logging.getLogger(__name__)
WORKERS = 12
_executor = ThreadPoolExecutor(max_workers=WORKERS, thread_name_prefix="investigation")
_slots = BoundedSemaphore(WORKERS)

ToolName = Literal[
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
]


class ToolArgs(BaseModel):
    merchant: str = Field(min_length=1, max_length=80)
    payment_id: str | None = Field(default=None, pattern=r"^PAY-[A-Z0-9-]{1,48}$")
    settlement_id: str | None = Field(default=None, pattern=r"^(?:SET|STL)-[A-Z0-9-]{1,48}$")
    scope_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")


class Evidence(BaseModel):
    id: str
    tool: ToolName
    title: str
    record_id: str | None
    data: dict[str, Any]


class ToolCall(BaseModel):
    tool: ToolName
    status: Literal["ok", "empty", "error", "timeout"]
    duration_ms: int
    attempt: int
    evidence_ids: list[str] = Field(default_factory=list)
    error: str | None = None


PAYMENT_FIELDS = (
    "id",
    "amount_minor",
    "currency",
    "status",
    "method",
    "gateway",
    "created_at",
    "updated_at",
    "ledger_ref",
    "refunded_minor",
    "flagged",
)
SETTLEMENT_FIELDS = (
    "id",
    "batch_id",
    "payment_id",
    "amount_minor",
    "currency",
    "status",
    "due_at",
    "settled_at",
    "updated_at",
)
ROW_TOOLS = {
    "get_payment_attempts": (
        "attempts",
        "Payment attempts",
        ("id", "attempt_no", "status", "error_code", "occurred_at"),
    ),
    "get_payment_events": (
        "events",
        "Webhook timeline",
        ("id", "provider_event_id", "event_type", "status", "occurred_at", "reason", "received_count"),
    ),
    "get_refund_history": (
        "refunds",
        "Refund history",
        ("id", "amount_minor", "currency", "status", "occurred_at"),
    ),
    "get_settlement": ("settlements", "Settlement records", SETTLEMENT_FIELDS),
    "get_ledger_transaction": (
        "ledger",
        "Ledger observations",
        (
            "reference",
            "transaction_id",
            "source",
            "currency",
            "debit_minor",
            "credit_minor",
            "observed_at",
            "availability",
        ),
    ),
    "compare_payment_records": (
        "provider_records",
        "Provider payment records",
        ("id", "status", "amount_minor", "currency", "refunded_minor", "occurred_at"),
    ),
}
REASONS = {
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
SAFE_IDENTIFIER = re.compile(r"[a-zA-Z0-9_.:+-]{1,120}")


def _project(row, fields):
    selected = {}
    for key in fields:
        if key not in row:
            continue
        value = row[key]
        if isinstance(value, str):
            value = (
                value
                if SAFE_IDENTIFIER.fullmatch(value) or (key == "gateway" and value in GATEWAYS)
                else "unrecognized"
            )
            if key in {"reason", "error_code"} and value not in REASONS:
                value = "unrecognized"
        if value is None or isinstance(value, (str, int, float)):
            selected[key] = value
    return selected


def _rows(value, fields, *, latest_first=False):
    if isinstance(value, dict):
        value = [value]
    values = value or []
    limited = values[-50:] if latest_first else values[:50]
    return [_project(row, fields) for row in limited]


def bounded_call(callback, timeout):
    if not _slots.acquire(blocking=False):
        raise TimeoutError("bounded_worker_capacity")
    try:
        task = _executor.submit(callback)
    except RuntimeError:
        _slots.release()
        raise
    task.add_done_callback(lambda _: _slots.release())
    return task.result(timeout=timeout)


@dataclass
class ToolSession:
    finance: Any
    args: ToolArgs
    timeout: float = 2.0
    evidence: list[Evidence] = field(default_factory=list)
    calls: list[ToolCall] = field(default_factory=list)
    payment: dict | None = None

    def by_tool(self, tool: ToolName) -> Evidence | None:
        return next((item for item in self.evidence if item.tool == tool), None)

    def invoke(self, tool: ToolName):
        for attempt in (1, 2):
            started = perf_counter()
            error_code = None
            item = None
            try:
                title, record_id, data, payment = bounded_call(lambda: self._read(tool), self.timeout)
                item = Evidence(
                    id=f"E-{len(self.evidence) + 1:02}",
                    tool=tool,
                    title=title,
                    record_id=record_id,
                    data=data,
                )
                self.evidence.append(item)
                if payment is not None:
                    self.payment = payment
                    self.args = self.args.model_copy(update={"payment_id": payment["id"]})
                status = "empty" if data.get("found") is False or data.get("rows") == [] else "ok"
            except TimeoutError:
                status, error_code = "timeout", "tool_timeout"
            except (OSError, ConnectionError) as exc:
                logger.warning(
                    "investigation tool unavailable tool=%s exception=%s", tool, type(exc).__name__
                )
                status, error_code = "error", "tool_unavailable"
            except Exception as exc:
                logger.warning("investigation tool failed tool=%s exception=%s", tool, type(exc).__name__)
                status, error_code = "error", "tool_error"
            call = ToolCall(
                tool=tool,
                status=status,
                duration_ms=round((perf_counter() - started) * 1000),
                attempt=attempt,
                evidence_ids=[item.id] if item else [],
                error=error_code,
            )
            self.calls.append(call)
            if error_code not in {"tool_timeout", "tool_unavailable"}:
                break
        return item

    def _read(self, tool):
        merchant, payment_id = self.args.merchant, self.args.payment_id
        if tool == "get_payment":
            settlement = None
            if self.args.settlement_id:
                settlement = self.finance.settlement(merchant, self.args.settlement_id)
                payment_id = settlement["payment_id"] if settlement else None
            payment = self.finance.payment(merchant, payment_id) if payment_id else None
            data = {
                "found": payment is not None,
                "record": _project(payment, PAYMENT_FIELDS) if payment else None,
            }
            return "Internal payment record", payment_id or self.args.settlement_id, data, payment
        if tool in ROW_TOOLS:
            key, title, fields = ROW_TOOLS[tool]
            records = (self.payment or {}).get(key)
            return (
                title,
                payment_id,
                {
                    "rows": _rows(records, fields, latest_first=key in {"attempts", "events", "refunds"}),
                    "total_rows": 1 if isinstance(records, dict) else len(records or []),
                },
                None,
            )
        if tool == "get_reconciliation_results" and payment_id:
            records = self.finance.payment_discrepancies(merchant, payment_id)
            fields = (
                "id",
                "run_id",
                "payment_id",
                "settlement_id",
                "kind",
                "severity",
                "impact_minor",
                "currency",
                "expected",
                "actual",
            )
            return "Reconciliation discrepancies", payment_id, {"rows": _rows(records, fields)}, None
        if tool == "get_reconciliation_results":
            scoped = self.args.scope_date
            runs = self.finance.runs(merchant)
            if scoped:
                next_day = (date.fromisoformat(scoped) + timedelta(days=1)).isoformat()
                run = next(
                    (row for row in runs if _matches_date(row.get("filters", {}), scoped, next_day)), None
                )
            else:
                run = next((row for row in runs if not row.get("filters")), None)
            row = _project(run or {}, ("id", "scanned", "matched", "discrepancy_count", "created_at"))
            row["impact_by_currency"] = _currency_amounts((run or {}).get("impact_by_currency"))
            return (
                "Latest reconciliation run",
                row.get("id"),
                {"found": run is not None, "record": row, "scope_date": scoped},
                None,
            )
        if tool in {"identify_anomaly", "get_gateway_health"}:
            anomalies = self.finance.anomalies(merchant)
            if tool == "get_gateway_health":
                anomalies = [row for row in anomalies if row.get("kind") == "failure_spike"]
            fields = (
                "id",
                "kind",
                "severity",
                "window_start",
                "window_end",
                "observed",
                "baseline",
                "threshold",
                "unit",
                "direction",
            )
            title = (
                "Merchant anomaly observations"
                if tool == "identify_anomaly"
                else "Gateway failure signals for this merchant"
            )
            return title, None, {"rows": _rows(anomalies, fields)}, None
        if tool in {"get_merchant_metrics", "calculate_failure_rate"}:
            overview = self.finance.overview(merchant)
            fields = (
                "total_volume_minor",
                "currency",
                "success_rate",
                "failed_payments",
                "pending_settlements",
                "pending_settlement_minor",
                "discrepancy_count",
                "payments_count",
            )
            record = _project(overview, fields)
            if tool == "calculate_failure_rate":
                rows = overview.get("trend") or overview.get("trends") or []
                fields = (
                    "date",
                    "label",
                    "count",
                    "payments",
                    "total",
                    "failed",
                    "failed_payments",
                    "success_rate",
                )
                return (
                    "Failure-rate observations",
                    None,
                    {"record": record, "rows": _rows(rows, fields)},
                    None,
                )
            return "Merchant operational metrics", None, {"record": record}, None
        raise ValueError("unknown read-only tool")


def _currency_amounts(value):
    if not isinstance(value, dict):
        return {}
    return {
        key: amount
        for key, amount in value.items()
        if isinstance(key, str) and re.fullmatch(r"[A-Z]{3}", key) and type(amount) is int and amount >= 0
    }


def _matches_date(filters, scoped, next_day):
    if set(filters) != {"start", "end"}:
        return False
    return all(
        datetime.fromisoformat(filters[key]) == datetime.combine(date.fromisoformat(boundary), time.min, UTC)
        for key, boundary in (("start", scoped), ("end", next_day))
    )
