from typing import Literal

from pydantic import BaseModel, Field

from .approvals import Proposal
from .investigation_tools import Evidence, ToolSession

Confidence = Literal["confirmed", "probable", "insufficient_evidence"]
CAPTURED = {"captured", "partially_refunded", "refunded"}
POSITIVE_SETTLEMENT = {"captured", "partially_refunded"}


class Finding(BaseModel):
    code: str
    status: Confidence
    statement: str
    evidence_ids: list[str] = Field(min_length=1)


def _finding(code, status, statement, *evidence: Evidence | None):
    return Finding(
        code=code,
        status=status,
        statement=statement,
        evidence_ids=[item.id for item in evidence if item is not None],
    )


def _records(item):
    return item.data.get("rows", []) if item else []


RECON_FINDINGS = {
    "missing_provider": (
        "missing_provider",
        "No matching provider payment appeared in the reconciliation inputs.",
    ),
    "duplicate_provider": ("duplicate_provider", "Multiple provider records reference the same payment."),
    "payment_amount_mismatch": (
        "payment_amount_mismatch",
        "The provider and internal records disagree on the payment amount.",
    ),
    "payment_currency_mismatch": (
        "payment_currency_mismatch",
        "The provider and internal records disagree on the payment currency.",
    ),
    "refund_mismatch": (
        "refund_mismatch",
        "Internal and provider records disagree on the cumulative refund amount.",
    ),
    "missing_settlement": (
        "missing_settlement",
        "The reconciliation run expected a settlement for this payment and found no matching record.",
    ),
    "duplicate_settlement": (
        "duplicate_settlement",
        "Multiple settlement records reference the same payment.",
    ),
    "settlement_amount_mismatch": (
        "settlement_amount_mismatch",
        "The settlement amount differs from the expected net amount in reconciliation.",
    ),
    "settlement_currency_mismatch": (
        "settlement_currency_mismatch",
        "The settlement currency differs from the payment currency in reconciliation.",
    ),
    "unexpected_settlement": (
        "unexpected_settlement",
        "A settlement exists for a payment state that does not qualify for settlement.",
    ),
    "missing_ledger": ("missing_ledger", "The reconciliation run found no matching ledger observation."),
    "unbalanced_ledger": (
        "unbalanced_ledger",
        "The ledger observation records different debit and credit totals.",
    ),
    "ledger_amount_mismatch": (
        "ledger_amount_mismatch",
        "The ledger amount differs from the payment amount in reconciliation.",
    ),
    "ledger_currency_mismatch": (
        "ledger_currency_mismatch",
        "The ledger currency differs from the payment currency in reconciliation.",
    ),
    "ledger_unavailable": (
        "ledger_unavailable",
        "Ledger verification was unavailable during the reconciliation run.",
    ),
}


def payment_findings(session: ToolSession):
    get = session.by_tool
    payment_evidence = get("get_payment")
    if not payment_evidence:
        return [], None
    payment = payment_evidence.data.get("record")
    if not payment:
        return [
            _finding(
                "payment_not_found",
                "insufficient_evidence",
                "No matching payment record is visible in this workspace.",
                payment_evidence,
            )
        ], None

    attempts, events = get("get_payment_attempts"), get("get_payment_events")
    settlement, ledger = get("get_settlement"), get("get_ledger_transaction")
    provider, recon = get("compare_payment_records"), get("get_reconciliation_results")
    provider_rows, settlement_rows, ledger_rows = _records(provider), _records(settlement), _records(ledger)
    discrepancies = {row.get("kind"): row for row in _records(recon)}
    status = payment.get("status")
    findings = []
    proposal = None

    conflict = bool(provider_rows) and any(row.get("status") != status for row in provider_rows)
    if conflict or "payment_state_mismatch" in discrepancies:
        findings.append(
            _finding(
                "conflicting_payment_state",
                "probable",
                "Internal and provider payment states disagree. Confirm which source reflects the latest event before taking action.",
                payment_evidence,
                provider,
                recon if "payment_state_mismatch" in discrepancies else None,
            )
        )

    delayed = [row for row in settlement_rows if row.get("status") == "delayed"]
    if delayed:
        findings.append(
            _finding(
                "delayed_settlement",
                "confirmed",
                "The settlement record is delayed. The provider-side reason for the delay requires additional evidence.",
                payment_evidence,
                settlement,
                recon if "delayed_settlement" in discrepancies else None,
            )
        )
        if _can_retry(payment, delayed, provider_rows, ledger_rows, settlement_rows, discrepancies, conflict):
            target = delayed[0]
            proposal = Proposal(
                payment_id=payment["id"],
                target_id=target["id"],
                action="retry_settlement",
                reason="The settlement is delayed and its amount and currency agree with the payment, provider and ledger evidence.",
                risks=["A manual retry changes the settlement status in the simulated provider."],
                preconditions=[
                    "The settlement remains delayed and its amount and currency remain unchanged.",
                    "The payment still qualifies for settlement at the recorded net amount.",
                ],
                impact_minor=target["amount_minor"],
                currency=target["currency"],
                evidence_ids=[item.id for item in (payment_evidence, settlement, provider, ledger) if item],
                target_snapshot={
                    key: target[key]
                    for key in ("status", "amount_minor", "currency", "updated_at")
                    if key in target
                },
            )

    for kind, (code, statement) in RECON_FINDINGS.items():
        if kind in discrepancies:
            strength = "insufficient_evidence" if kind == "ledger_unavailable" else "confirmed"
            findings.append(_finding(code, strength, statement, recon))

    attempt_rows = _records(attempts)
    latest_failed = next(
        (
            row
            for row in sorted(attempt_rows, key=lambda item: item.get("attempt_no") or 0, reverse=True)
            if row.get("status") == "failed"
        ),
        None,
    )
    has_duplicate = any((row.get("received_count") or 0) > 1 for row in _records(events))
    if has_duplicate:
        findings.append(
            _finding(
                "duplicate_webhook",
                "confirmed",
                "The same provider webhook identifier was received more than once.",
                events,
            )
        )
    authorized_times = [
        row["occurred_at"]
        for row in _records(events)
        if row.get("event_type") == "payment.authorized" and row.get("occurred_at")
    ]
    captured_times = [
        row["occurred_at"]
        for row in _records(events)
        if row.get("event_type") == "payment.captured" and row.get("occurred_at")
    ]
    if authorized_times and captured_times and min(captured_times) < min(authorized_times):
        findings.append(
            _finding(
                "out_of_order_events",
                "confirmed",
                "The provider timestamped the capture before the authorization event. Review the event timeline to distinguish timing from state changes.",
                events,
            )
        )
    refunds = get("get_refund_history")
    if (
        refunds
        and "refund_mismatch" not in discrepancies
        and any(row.get("refunded_minor") != payment.get("refunded_minor", 0) for row in provider_rows)
    ):
        findings.append(
            _finding(
                "refund_mismatch",
                "confirmed",
                "The provider and internal payment records disagree on the cumulative refund amount.",
                payment_evidence,
                provider,
                refunds,
            )
        )
    if status == "failed" and latest_failed:
        error = latest_failed.get("error_code")
        if error in {"gateway_timeout", "gateway_unavailable", "processor_unavailable"}:
            statement = (
                "The latest failed attempt recorded a gateway timeout before completion."
                if error == "gateway_timeout"
                else "The latest failed attempt recorded an unavailable gateway or processor."
            )
            findings.append(
                _finding(
                    error, "probable" if conflict else "confirmed", statement, payment_evidence, attempts
                )
            )
            if not conflict and not payment.get("flagged"):
                proposal = Proposal(
                    payment_id=payment["id"],
                    target_id=payment["id"],
                    action="flag_payment",
                    reason="The payment failed at the gateway. Flag the payment for an operator to review the incident.",
                    risks=["This adds a manual review flag to a synthetic payment record."],
                    preconditions=["The payment is still failed and has not already been flagged."],
                    impact_minor=0,
                    currency=payment["currency"],
                    evidence_ids=[payment_evidence.id, attempts.id],
                    target_snapshot={
                        key: payment[key] for key in ("status", "flagged", "updated_at") if key in payment
                    },
                )
        elif error in {
            "insufficient_funds",
            "card_declined",
            "issuer_declined",
            "authentication_failed",
            "generic_decline",
            "risk_declined",
            "bank_decline",
        }:
            statement = {
                "insufficient_funds": "The latest failed attempt reported insufficient funds.",
                "authentication_failed": "The latest failed attempt reported an authentication failure.",
            }.get(error, "The latest failed attempt recorded a decline from the processor or issuer.")
            findings.append(
                _finding(
                    error, "probable" if conflict else "confirmed", statement, payment_evidence, attempts
                )
            )

    if status == "authorized" and not any(row.get("status") in CAPTURED for row in provider_rows):
        findings.append(
            _finding(
                "authorization_without_capture",
                "confirmed",
                "The available records show authorization without capture. A provider capture response would explain the missing transition.",
                payment_evidence,
                provider,
            )
        )
    if not findings:
        if (
            status in CAPTURED
            and provider_rows
            and settlement_rows
            and ledger_rows
            and not discrepancies
            and not conflict
        ):
            if _currently_aligned(payment, provider_rows, settlement_rows, ledger_rows):
                findings.append(
                    _finding(
                        "records_aligned",
                        "confirmed",
                        "The captured payment, provider record, settlement and ledger agree on the recorded amounts and currency.",
                        payment_evidence,
                        provider,
                        settlement,
                        ledger,
                    )
                )
        if not findings:
            findings.append(
                _finding(
                    "insufficient_evidence",
                    "insufficient_evidence",
                    "The available payment records do not establish a root cause. Review the provider response and any missing observations.",
                    payment_evidence,
                    attempts,
                    provider,
                )
            )
    return findings, proposal


def _matching_amounts(payment, provider_rows, ledger_rows):
    amount, currency = payment.get("amount_minor"), payment.get("currency")
    if type(amount) is not int or len(provider_rows) != 1 or len(ledger_rows) != 1:
        return False
    provider, ledger = provider_rows[0], ledger_rows[0]
    return (
        provider.get("status") == payment.get("status")
        and provider.get("amount_minor") == amount
        and provider.get("refunded_minor", 0) == payment.get("refunded_minor", 0)
        and ledger.get("availability") != "unavailable"
        and ledger.get("debit_minor") == ledger.get("credit_minor") == amount
        and provider.get("currency") == ledger.get("currency") == currency
    )


def _correct_settlement(payment, settlement):
    amount = payment.get("amount_minor")
    refunded = payment.get("refunded_minor", 0)
    return (
        type(amount) is int
        and type(refunded) is int
        and settlement.get("amount_minor") == amount - refunded
        and settlement.get("currency") == payment.get("currency")
    )


def _can_retry(payment, delayed, providers, ledgers, settlements, discrepancies, conflict):
    return (
        payment.get("status") in POSITIVE_SETTLEMENT
        and len(delayed) == len(settlements) == 1
        and not conflict
        and set(discrepancies).issubset({"delayed_settlement"})
        and _matching_amounts(payment, providers, ledgers)
        and _correct_settlement(payment, delayed[0])
    )


def _currently_aligned(payment, providers, settlements, ledgers):
    return (
        len(settlements) == 1
        and _matching_amounts(payment, providers, ledgers)
        and _correct_settlement(payment, settlements[0])
    )


ANOMALY_DESCRIPTIONS = {
    "failure_spike": "Payment failures exceeded the configured baseline threshold in the observed window.",
    "refund_spike": "Refund activity exceeded the configured baseline threshold in the observed window.",
    "settlement_delay": "Delayed settlements exceeded the configured baseline threshold in the observed window.",
    "duplicate_spike": "Duplicate webhook activity exceeded the configured baseline threshold in the observed window.",
    "volume_spike": "Payment volume moved outside the configured baseline threshold in the observed window.",
}


def merchant_findings(session: ToolSession, objective: str):
    get = session.by_tool
    findings = []
    if objective == "anomaly":
        anomaly = get("identify_anomaly")
        kinds = dict.fromkeys(row.get("kind") for row in _records(anomaly))
        for kind in kinds:
            if kind in ANOMALY_DESCRIPTIONS:
                findings.append(_finding(kind, "confirmed", ANOMALY_DESCRIPTIONS[kind], anomaly))
        if anomaly and not findings:
            findings.append(
                _finding(
                    "no_threshold_crossing",
                    "insufficient_evidence",
                    "The detector returned no threshold crossings for this merchant in its configured windows.",
                    anomaly,
                )
            )
    if objective == "reconciliation":
        recon = get("get_reconciliation_results")
        record = (recon.data.get("record") or {}) if recon else {}
        scope = recon.data.get("scope_date") if recon else None
        if not scope and (window := record.get("window")):
            scope = f"{window['start']} through {window['end']} (exclusive)"
        if recon and recon.data.get("found"):
            count = record.get("discrepancy_count", 0)
            impact = record.get("impact_by_currency", {})
            impact_text = ", ".join(
                f"{value:,} {currency} minor units" for currency, value in sorted(impact.items())
            )
            statement = (
                f"The latest reconciliation for {scope} UTC recorded {count:,} discrepancies."
                if scope
                else f"The latest reconciliation run recorded {count:,} discrepancies."
            )
            if impact_text:
                statement += f" It reported impact by currency of {impact_text}."
            findings.append(_finding("reconciliation_summary", "confirmed", statement, recon))
        elif recon:
            statement = (
                f"Run reconciliation for {scope} UTC to collect evidence for that window."
                if scope
                else "Run reconciliation to collect a comparison of payment, provider, settlement and ledger records."
            )
            findings.append(_finding("no_reconciliation_run", "insufficient_evidence", statement, recon))
    if objective == "merchant_analytics":
        failure = get("calculate_failure_rate")
        metrics = failure or get("get_merchant_metrics")
        for tool, code, population, affected in (
            ("get_failure_rate_by_window", "merchant_failure_rate", "payments", "failures"),
            ("get_payment_method_metrics", "payment_method_failure_rates", "payments", "failures"),
            ("get_settlement_delay_metrics", "settlement_delay_rates", "due settlements", "delays"),
        ):
            if window := get(tool):
                return [_window_finding(window, code, population, affected, metrics)], None
        if session.args.window:
            return [], None
        if metrics:
            counts = metrics.data.get("record") or {}
            total, failed = counts.get("payments_count"), counts.get("failed_payments")
            if type(total) is int and type(failed) is int and total > 0:
                bp = (10000 * failed + total // 2) // total
                statements = [
                    f"The workspace recorded {failed:,} failed payments across {total:,} payment records, a failure rate of {bp // 100}.{bp % 100:02d}%."
                ]
                comparison = _compare_failure_trend(_records(failure))
                if comparison:
                    statements.append(comparison)
                findings.append(_finding("merchant_failure_rate", "confirmed", " ".join(statements), metrics))
            elif total == 0:
                findings.append(
                    _finding(
                        "empty_merchant_metrics",
                        "insufficient_evidence",
                        "The workspace has no payments in the available metrics.",
                        metrics,
                    )
                )
    return findings, None


def _window_finding(evidence, code, population, affected, context):
    rows = _records(evidence)
    if not any(row["period"] == "current" and row["total"] for row in rows):
        return _finding(
            "empty_merchant_metrics", "insufficient_evidence",
            f"There are no {population} recorded in the requested UTC window.", evidence,
        )
    statements = []
    for row in rows:
        scope = f"{row['dimension']} in " if row["dimension"] != "all" else ""
        start, end = row["start"], row["end"]
        rate = row["rate_bps"]
        message = f"{row['affected']:,} {affected} across {row['total']:,} {population} ({rate // 100}.{rate % 100:02d}%)."
        if not row["total"]:
            message = f"no {population}."
        statements.append(f"{scope}{start} to {end} UTC (exclusive) recorded {message}")
    return _finding(code, "confirmed", " ".join(statements), evidence, context)


def _compare_failure_trend(rows):
    comparable = []
    for row in rows:
        date = row.get("date") or row.get("label")
        total = next((row[key] for key in ("payments", "total", "count") if key in row), None)
        failed = row.get("failed", row.get("failed_payments"))
        if not isinstance(date, str) or type(total) is not int or type(failed) is not int or total <= 0:
            continue
        comparable.append((date, total, failed))
    if len(comparable) < 2:
        return None
    recent = sorted(comparable)[-8:]
    day, count, failed = recent[-1]
    prior = recent[:-1]
    prior_total, prior_failed = sum(row[1] for row in prior), sum(row[2] for row in prior)
    today_bp = (10000 * failed + count // 2) // count
    prior_bp = (10000 * prior_failed + prior_total // 2) // prior_total
    return (
        f"The latest observed day, {day}, recorded {today_bp // 100}.{today_bp % 100:02d}% failures. "
        f"The previous {len(prior)} observed days recorded {prior_bp // 100}.{prior_bp % 100:02d}%."
    )
