import json
import logging
import re
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from threading import BoundedSemaphore
from time import perf_counter
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from .domain import GATEWAYS, METHODS, iso, utc_now
from .investigation_contracts import MetricWindow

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
    "get_related_incidents",
    "get_payment_method_metrics",
    "get_settlement_delay_metrics",
    "get_failure_rate_by_window",
]


class ToolArgs(BaseModel):
    merchant: str = Field(min_length=1, max_length=80)
    payment_id: str | None = Field(default=None, pattern=r"^PAY-[A-Z0-9-]{1,48}$")
    settlement_id: str | None = Field(default=None, pattern=r"^(?:SET|STL)-[A-Z0-9-]{1,48}$")
    scope_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    window: MetricWindow | None = None
    comparison_window: MetricWindow | None = None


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
    arguments: dict[str, str] = Field(default_factory=dict)


class ReadArguments(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class GatewayArguments(ReadArguments):
    gateway_id: Literal["Razor Mock", "Swift Mock"]


class Observation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rows: list[dict[str, Any]] = Field(default_factory=list, max_length=50)
    record: dict[str, Any] | None = None
    total_rows: int | None = Field(default=None, ge=0)
    found: bool | None = None
    scope_date: str | None = None


@dataclass(frozen=True)
class ToolSpec:
    description: str
    scope: Literal["workspace", "entity", "verified_payment", "metric_window"]
    executor: str
    input_schema: type[ReadArguments] = ReadArguments
    output_schema: type[Observation] = Observation
    timeout: float = 3.0
    retries: int = 1


TOOL_REGISTRY: dict[ToolName, ToolSpec] = {
    "get_payment": ToolSpec("Read the merchant's internal payment record.", "entity", "_read"),
    "get_payment_attempts": ToolSpec("Inspect recorded attempts and failure codes.", "verified_payment", "_read"),
    "get_payment_events": ToolSpec("Inspect webhook delivery, ordering, and repeats.", "verified_payment", "_read"),
    "get_refund_history": ToolSpec("Compare recorded refund history.", "verified_payment", "_read"),
    "get_settlement": ToolSpec("Inspect the linked settlement and its state.", "verified_payment", "_read"),
    "get_ledger_transaction": ToolSpec("Check the linked ledger totals and provenance.", "verified_payment", "_read"),
    "get_reconciliation_results": ToolSpec("Read deterministic reconciliation evidence.", "workspace", "_read"),
    "compare_payment_records": ToolSpec("Compare provider and internal payment records.", "verified_payment", "_read"),
    "identify_anomaly": ToolSpec("Read observed merchant anomalies.", "workspace", "_read"),
    "get_merchant_metrics": ToolSpec("Read operational totals for this merchant.", "workspace", "_read"),
    "get_gateway_health": ToolSpec("Check whether this gateway has a broader failure signal.", "verified_payment", "_gateway_health", GatewayArguments),
    "calculate_failure_rate": ToolSpec("Read merchant-wide failure counts and recent daily history.", "workspace", "_read"),
    "get_related_incidents": ToolSpec("Find recent failed payments for the observed gateway.", "verified_payment", "_related_incidents", GatewayArguments),
    "get_payment_method_metrics": ToolSpec("Compare failed and total payments by method in the selected windows.", "metric_window", "_payment_metrics"),
    "get_settlement_delay_metrics": ToolSpec("Compare delayed settlement records in the selected windows.", "metric_window", "_settlement_metrics"),
    "get_failure_rate_by_window": ToolSpec("Measure payment failure rates for the selected windows.", "metric_window", "_payment_metrics"),
}


class ToolPolicyError(ValueError):
    pass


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
            "provenance",
            "last_verified_at",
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
                or (key == "method" and value in METHODS)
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
    try:
        return task.result(timeout=timeout)
    except TimeoutError:
        task.cancel()
        raise


@dataclass
class ToolSession:
    finance: Any
    args: ToolArgs
    timeout: float = 2.0
    evidence: list[Evidence] = field(default_factory=list)
    calls: list[ToolCall] = field(default_factory=list)
    payment: dict | None = None
    deadline: float | None = None
    invoked: set[tuple] = field(default_factory=set)

    def by_tool(self, tool: ToolName) -> Evidence | None:
        return next((item for item in self.evidence if item.tool == tool), None)

    def validate_arguments(self, tool, supplied=None):
        spec = TOOL_REGISTRY.get(tool)
        if spec is None:
            raise ToolPolicyError("unknown_tool")
        params = spec.input_schema.model_validate(supplied or {}).model_dump()
        if spec.scope == "entity" and not (self.args.payment_id or self.args.settlement_id):
            raise ToolPolicyError("missing_entity")
        if spec.scope == "verified_payment" and not self.payment:
            raise ToolPolicyError("payment_scope_unavailable")
        if spec.scope == "metric_window" and not self.args.window:
            raise ToolPolicyError("metric_scope_unavailable")
        if "gateway_id" in params and params["gateway_id"] != (self.payment or {}).get("gateway"):
            raise ToolPolicyError("gateway_scope_violation")
        if (tool, tuple(sorted(params.items()))) in self.invoked:
            raise ToolPolicyError("duplicate_tool_call")
        return params

    def invoke(self, tool: ToolName, supplied: dict | None = None):
        params = self.validate_arguments(tool, supplied)
        spec = TOOL_REGISTRY[tool]
        self.invoked.add((tool, tuple(sorted(params.items()))))
        for attempt in range(1, spec.retries + 2):
            started = perf_counter()
            error_code = None
            item = None
            try:
                remaining = self.deadline - started if self.deadline is not None else self.timeout
                if remaining <= 0:
                    raise TimeoutError("investigation_deadline")
                timeout = min(self.timeout, spec.timeout, remaining)
                execute = getattr(self, spec.executor)
                title, record_id, data, payment = bounded_call(lambda: execute(tool, params), timeout)
                data = spec.output_schema.model_validate(data).model_dump(exclude_unset=True)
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
                arguments=params,
            )
            self.calls.append(call)
            if error_code not in {"tool_timeout", "tool_unavailable"} or (
                self.deadline is not None and perf_counter() >= self.deadline
            ):
                break
        return item

    def _read(self, tool, params):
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
            window = self.args.window or (MetricWindow.day(date.fromisoformat(scoped)) if scoped else None)
            filters = {}
            if window:
                filters = {
                    key: iso(datetime.combine(day, time.min, UTC))
                    for key, day in (("start", window.start), ("end", window.end))
                }
            with self.finance.db.connect() as conn:
                result = conn.execute(
                    """SELECT * FROM reconciliation_runs WHERE merchant_id = ? AND filters = ?
                       ORDER BY created_at DESC, id DESC LIMIT 1""",
                    (merchant, json.dumps(filters, sort_keys=True)),
                ).fetchone()
            run = dict(result) if result else {}
            row = _project(run, ("id", "scanned", "matched", "discrepancy_count", "created_at"))
            row["impact_by_currency"] = _currency_amounts(json.loads(run.get("impact_by_currency", "{}")))
            if window:
                row["window"] = window.model_dump(mode="json")
            return (
                "Latest reconciliation run",
                row.get("id"),
                {"found": bool(run), "record": row, "scope_date": scoped},
                None,
            )
        if tool == "identify_anomaly":
            anomalies = self.finance.anomalies(merchant)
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
            return "Merchant anomaly observations", None, {"rows": _rows(anomalies, fields)}, None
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

    def _gateway_intervals(self):
        attempts = self.by_tool("get_payment_attempts")
        rows = attempts.data.get("rows", []) if attempts else []
        times = [row["occurred_at"] for row in rows if row.get("occurred_at") and row["status"] == "failed"]
        anchor = max(times, default=self.payment["created_at"])
        end = datetime.fromisoformat(anchor) + timedelta(hours=2)
        start = end - timedelta(days=1)
        return iso(start - timedelta(days=1)), iso(start), iso(end)

    def _gateway_health(self, tool, params):
        gateway = params["gateway_id"]
        prior_start, start, end = self._gateway_intervals()
        with self.finance.db.connect() as conn:
            rows = conn.execute(
                """SELECT CASE WHEN created_at < ? THEN 'previous' ELSE 'current' END AS period,
                   COUNT(*) AS total, SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END) AS failed
                   FROM payments WHERE merchant_id = ? AND gateway = ? AND created_at >= ? AND created_at < ?
                   GROUP BY 1""",
                (start, self.args.merchant, gateway, prior_start, end),
            ).fetchall()
        totals = {row["period"]: dict(row) for row in rows}
        active = totals.get("current", {"total": 0, "failed": 0})
        previous = totals.get("previous", {"total": 0, "failed": 0})
        current_rate, prior_rate = (_rate(group["failed"], group["total"]) for group in (active, previous))
        enough = active["total"] >= 8 and previous["total"] >= 4
        signal = "insufficient_samples"
        if enough:
            signal = "elevated" if active["failed"] >= 3 and current_rate - prior_rate >= 800 else "normal"
        return "Gateway failure comparison", gateway, {
            "record": {"gateway": gateway, "current_count": active["total"], "current_failed": active["failed"],
                       "previous_count": previous["total"], "previous_failed": previous["failed"],
                       "current_rate_bps": current_rate, "previous_rate_bps": prior_rate,
                       "start": start, "end": end, "signal": signal}
        }, None

    def _related_incidents(self, tool, params):
        gateway = params["gateway_id"]
        _, start, end = self._gateway_intervals()
        with self.finance.db.connect() as conn:
            rows = conn.execute(
                """SELECT id, status, method, gateway, created_at FROM payments
                   WHERE merchant_id = ? AND gateway = ? AND status = 'failed' AND id <> ?
                     AND created_at >= ? AND created_at < ? ORDER BY created_at DESC, id DESC LIMIT 5""",
                (self.args.merchant, gateway, self.args.payment_id, start, end),
            ).fetchall()
        fields = ("id", "status", "method", "gateway", "created_at")
        return "Related failed payments at this gateway", gateway, {"rows": _rows([dict(row) for row in rows], fields)}, None

    def _payment_metrics(self, tool, params):
        by_method = tool == "get_payment_method_metrics"
        grouping = "method" if by_method else "'all'"
        query = f"""SELECT {grouping} AS dimension, COUNT(*) AS total,
                    COALESCE(SUM(CASE WHEN status='failed' THEN 1 ELSE 0 END), 0) AS affected
                    FROM payments WHERE merchant_id = ? AND created_at >= ? AND created_at < ?"""
        query += " GROUP BY method ORDER BY method" if by_method else ""
        title = "Payment failures by method and window" if by_method else "Failure rates by UTC window"
        return self._window_rows(title, query, dimensions=set(METHODS) if by_method else {"all"})

    def _settlement_metrics(self, tool, params):
        query = """SELECT 'all' AS dimension, COUNT(*) AS total,
                   COALESCE(SUM(CASE WHEN settled_at IS NULL OR settled_at > due_at THEN 1 ELSE 0 END), 0) AS affected
                   FROM settlements WHERE merchant_id = ? AND due_at >= ? AND due_at < ? AND due_at <= ?"""
        return self._window_rows("Delayed settlements by UTC due date", query, dimensions={"all"}, cutoff=True)

    def _window_rows(self, title, query, *, dimensions, cutoff=False):
        results = []
        with self.finance.db.connect() as conn:
            for label, window in (("current", self.args.window), ("previous", self.args.comparison_window)):
                if not window:
                    continue
                start, end = (iso(datetime.combine(value, time.min, UTC)) for value in (window.start, window.end))
                params = (self.args.merchant, start, end)
                if cutoff:
                    params += (iso(utc_now()),)
                for row in conn.execute(query, params):
                    if row["dimension"] in dimensions:
                        results.append({
                            "period": label, "dimension": row["dimension"], "start": window.start.isoformat(),
                            "end": window.end.isoformat(), "total": row["total"], "affected": row["affected"],
                            "rate_bps": _rate(row["affected"], row["total"]),
                        })
        return title, None, {"rows": results}, None


def _rate(count, total):
    return (10000 * count + total // 2) // total if total else 0


def _currency_amounts(value):
    if not isinstance(value, dict):
        return {}
    return {
        key: amount
        for key, amount in value.items()
        if isinstance(key, str) and re.fullmatch(r"[A-Z]{3}", key) and type(amount) is int and amount >= 0
    }
