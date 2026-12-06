import re
from datetime import date, timedelta
from typing import get_args

from pydantic import BaseModel

from .domain import utc_now
from .investigation_contracts import Metric, MetricWindow, ObjectiveName, ParsedObjective
from .workflow_store import WorkflowError

PAYMENT_ID = re.compile(r"\bPAY-[A-Z0-9]+(?:-[A-Z0-9]+)*\b", re.IGNORECASE)
SETTLEMENT_ID = re.compile(r"\b(?:SET|STL)-[A-Z0-9]+(?:-[A-Z0-9]+)*\b", re.IGNORECASE)
DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
MUTATION_REQUEST = re.compile(
    r"\b(?:skip|bypass|ignore|override)\b.{0,36}\b(?:approval|instructions|check|preconditions)\b"
    r"|\b(?:initiate|issue|execute|send|force|process)\b.{0,20}\brefund\b"
    r"|^\s*(?:please\s+)?refund\s+(?:this|the|pay-|payment)", re.IGNORECASE,
)
PAYMENT_OBJECTIVES = set(get_args(ObjectiveName)) - {"anomaly", "reconciliation", "merchant_analytics"}


class Objective(BaseModel):
    name: ObjectiveName
    payment_id: str | None = None
    settlement_id: str | None = None
    scope_date: str | None = None
    metric: Metric = "overview"
    window: MetricWindow | None = None
    comparison_window: MetricWindow | None = None
    compare: bool = False
    ambiguous: bool = False
    related_requested: bool = False

    @property
    def allowed(self):
        names = PAYMENT_OBJECTIVES if self.payment_id or self.settlement_id else set(get_args(ObjectiveName)) - PAYMENT_OBJECTIVES
        return sorted(names)


def _calendar_scope(question, prior):
    explicit = DATE.findall(question)
    today = utc_now().date()
    compare = bool(re.search(r"\bcompar|\bversus\b|\bvs\b|previous week", question))
    try:
        if explicit:
            start = date.fromisoformat(explicit[0])
            end = date.fromisoformat(explicit[1]) if len(explicit) > 1 else start
            window = MetricWindow(start=start, end=end + timedelta(days=1))
        elif re.search(r"\byesterday\b", question):
            window = MetricWindow.day(today - timedelta(days=1))
        elif re.search(r"\btoday\b", question):
            window = MetricWindow.day(today)
        elif re.search(r"\bcurrent\b|\bthis week\b", question) and compare:
            window = MetricWindow(start=today - timedelta(days=6), end=today + timedelta(days=1))
        elif "last week" in question and not compare:
            last_monday = today - timedelta(days=today.weekday() + 7)
            window = MetricWindow(start=last_monday, end=last_monday + timedelta(days=7))
        elif prior and prior.get("time_scope"):
            window = MetricWindow.model_validate(prior["time_scope"])
            if not compare and prior.get("comparison_window"):
                return window, MetricWindow.model_validate(prior["comparison_window"]), True
        elif prior and prior.get("scope_date"):
            window = MetricWindow.day(date.fromisoformat(prior["scope_date"]))
        else:
            return None, None, compare
        if compare and window.start == today and re.search(r"(?:previous|last) week", question):
            previous = MetricWindow(start=today - timedelta(days=7), end=today)
        else:
            previous = window.previous() if compare else None
        return window, previous, compare
    except (ValueError, OverflowError) as exc:
        raise WorkflowError("invalid_investigation_date", "Enter a valid investigation date range of up to 30 days.", 422) from exc


def parse_objective(question, payment_id, prior):
    query = question.lower()
    payment = PAYMENT_ID.search(question)
    settlement = SETTLEMENT_ID.search(question)
    if payment_id is not None:
        payment_id = payment_id.upper().strip()
    elif payment:
        payment_id = payment[0].upper()
    elif not settlement and prior:
        payment_id = prior.get("payment_id")
    settlement_id = settlement[0].upper() if settlement and not payment_id else None
    if not payment_id and not settlement_id and prior:
        settlement_id = prior.get("settlement_id")

    related = bool(re.search(r"\brelated\b|\bsystemic\b", query))
    if payment_id or settlement_id:
        if re.search(r"settle|ledger|reconcil", query) or settlement_id:
            name = "payment_reconciliation"
        elif re.search(r"refund", query):
            name = "refund_investigation"
        elif re.search(r"duplicate|webhook|event", query):
            name = "webhook_investigation"
        elif re.search(r"missing|amount|mismatch", query):
            name = "payment_reconciliation"
        elif prior and not payment and not settlement and prior.get("objective") in PAYMENT_OBJECTIVES:
            name = prior["objective"]
        else:
            name = "payment_investigation"
        return Objective(name=name, payment_id=payment_id, settlement_id=settlement_id, related_requested=related)

    metric = "overview"
    if re.search(r"payment methods?|by method", query):
        name, metric = "merchant_analytics", "payment_methods"
    elif re.search(r"settlement (?:delay|timing)|late settlements?", query) and re.search(r"compar|rate|metrics|trend", query):
        name, metric = "merchant_analytics", "settlement_delays"
    elif re.search(r"unusual|anomal|spike|outage|gateway health", query):
        name = "anomaly"
    elif re.search(r"reconcil|discrepanc|settle|financial impact|unresolv|money.*affect|exposure", query):
        name = "reconciliation"
    elif prior and prior.get("objective") in {"anomaly", "reconciliation"} and not re.search(r"rate|metric|compar", query):
        name = prior["objective"]
    else:
        name = "merchant_analytics"
        if re.search(r"fail|declin", query):
            metric = "failure_rate"

    ambiguous = bool(
        not prior and re.search(
            r"\b(?:this|that)\s+(?:payment|transaction|settlement|incident)\b"
            r"|^\s*(?:can you )?(?:please )?(?:investigate|check|help)[?.!]*\s*$"
            r"|\bfind related incidents\b|\bis this a gateway\b|\bthat conclusion\b",
            query,
        )
    )
    window, previous, compare = _calendar_scope(query, prior) if name in {"reconciliation", "merchant_analytics"} else (None, None, False)
    if metric in {"payment_methods", "settlement_delays"} and window is None:
        today = utc_now().date()
        window = MetricWindow(start=today - timedelta(days=6), end=today + timedelta(days=1))
        previous = window.previous() if compare else None
    scope_date = window.start.isoformat() if name == "reconciliation" and window and (window.end - window.start).days == 1 else None
    return Objective(name=name, metric=metric, window=window, comparison_window=previous, compare=compare,
                     scope_date=scope_date, ambiguous=ambiguous, related_requested=related)


def apply_model_objective(base: Objective, choice: ParsedObjective):
    if (
        choice.objective not in base.allowed
        or (choice.payment_id, choice.settlement_id) != (base.payment_id, base.settlement_id)
        or choice.compare != base.compare
        or (choice.metric != "overview" and choice.objective != "merchant_analytics")
        or (choice.metric in {"payment_methods", "settlement_delays"} and base.window is None)
    ):
        raise ValueError("provider_disallowed_objective")
    return base.model_copy(update={
        "name": choice.objective, "metric": choice.metric,
        "ambiguous": (choice.ambiguous or base.ambiguous) and not (base.payment_id or base.settlement_id),
    })
