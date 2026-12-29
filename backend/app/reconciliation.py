"""Deterministic reconciliation of independently stored payment evidence."""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any
from uuid import uuid4

from .db import Connection
from .domain import CAPTURED_STATES, FinanceError, found, iso


def unpack_run(row, discrepancies: list[dict] | None = None) -> dict:
    result = dict(row)
    result["filters"] = json.loads(result["filters"])
    result["impact_by_currency"] = json.loads(result["impact_by_currency"])
    if discrepancies is not None:
        result["discrepancies"] = discrepancies
    return result


def unpack_discrepancy(row) -> dict:
    result = dict(row)
    result["expected"] = json.loads(result["expected"])
    result["actual"] = json.loads(result["actual"])
    return result


def discrepancy_rows(conn: Connection, merchant: str, run_id: str, payment_id: str | None = None) -> list[dict]:
    sql = "SELECT * FROM discrepancies WHERE merchant_id = ? AND run_id = ?"
    params = [merchant, run_id]
    if payment_id:
        sql += " AND payment_id = ?"
        params.append(payment_id)
    return [unpack_discrepancy(row) for row in conn.execute(sql + " ORDER BY payment_id, id", params)]


def normalize_filters(raw: dict) -> dict:
    filters = {}
    for key, aliases in {
        "payment_id": ("payment_id",),
        "batch_id": ("batch_id", "settlement_batch"),
        "start": ("start", "date_from", "from_date"),
        "end": ("end", "date_to", "to_date"),
    }.items():
        value = next((raw[name] for name in aliases if raw.get(name)), None)
        if value is None:
            continue
        if key in {"start", "end"}:
            try:
                text = str(value)
                moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
                if len(text) == 10:
                    moment = datetime.fromisoformat(f"{text}T00:00:00+00:00")
                    if key == "end":
                        moment += timedelta(days=1)
                value = iso(moment)
            except ValueError as exc:
                raise FinanceError("invalid_date", "Use an ISO date or an ISO timestamp with a timezone") from exc
        filters[key] = str(value)
    if {"start", "end"} <= filters.keys() and filters["start"] >= filters["end"]:
        raise FinanceError("invalid_date_range", "The start date must precede the end date")
    return filters


def payment_scope(merchant: str, filters: dict, provider_only: bool = False) -> tuple[str, list[str]]:
    table = "provider_payments" if provider_only else "payments"
    time_column = "occurred_at" if provider_only else "created_at"
    clauses = ["p.merchant_id = ?"]
    params = [merchant]
    if "payment_id" in filters:
        clauses.append(f"p.{'payment_id' if provider_only else 'id'} = ?")
        params.append(filters["payment_id"])
    if "start" in filters:
        clauses.append(f"p.{time_column} >= ?")
        params.append(filters["start"])
    if "end" in filters:
        clauses.append(f"p.{time_column} < ?")
        params.append(filters["end"])
    if "batch_id" in filters and not provider_only:
        clauses.append(
            "EXISTS (SELECT 1 FROM settlements s WHERE s.merchant_id=p.merchant_id AND s.payment_id=p.id AND s.batch_id=?)"
        )
        params.append(filters["batch_id"])
    if provider_only:
        clauses.append("NOT EXISTS (SELECT 1 FROM payments i WHERE i.merchant_id=p.merchant_id AND i.id=p.payment_id)")
    return f"SELECT p.* FROM {table} p WHERE " + " AND ".join(clauses), params


def _related(
    conn: Connection,
    table: str,
    scope: tuple[str, list[str]],
    order: str,
    *,
    merchant: str | None = None,
) -> dict[str, list[dict]]:
    grouped = defaultdict(list)
    if merchant is not None:
        # Fast path for unfiltered full-merchant reconciliation: avoid re-materializing
        # the scoped payments CTE and joining it five separate times.
        rows = conn.execute(
            f"SELECT * FROM {table} WHERE merchant_id=? ORDER BY {order}",
            (merchant,),
        )
    else:
        sql, params = scope
        rows = conn.execute(
            f"WITH scoped AS ({sql}) SELECT r.* FROM {table} r JOIN scoped p ON "
            f"r.payment_id=p.id AND r.merchant_id=p.merchant_id ORDER BY {order}",
            params,
        )
    for row in rows:
        grouped[row["payment_id"]].append(dict(row))
    return grouped


def _inspect(payment: dict, provider: list[dict], settlements: list[dict], ledger: dict | None,
             events: list[dict], refunds: list[dict], now_text: str) -> list[dict]:
    payment_id = payment["id"]
    currency = payment["currency"]
    gross = payment["amount_minor"]
    net = gross - payment["refunded_minor"]
    captured = payment["status"] in CAPTURED_STATES
    findings = []

    def add(kind: str, severity: str, summary: str, expected: Any, actual: Any, impact: int = 0,
            settlement_id: str | None = None, *, evidence_currency: str | None = None) -> None:
        findings.append({
            "payment_id": payment_id, "settlement_id": settlement_id, "kind": kind, "severity": severity,
            "summary": summary, "expected": expected, "actual": actual, "impact_minor": impact,
            "currency": evidence_currency or currency,
        })

    if not provider:
        add("missing_provider", "high", "Internal payment has no provider record", payment_id, None, net if captured else 0)
    else:
        if len(provider) > 1:
            add("duplicate_provider", "medium", "Several provider records carry this payment ID", 1, len(provider))
        external = provider[0]
        if external["currency"] != currency:
            add("payment_currency_mismatch", "high", "The provider reported a different payment currency", currency,
                external["currency"], net if captured else 0)
        elif gross != external["amount_minor"]:
            add("payment_amount_mismatch", "high", "Internal and provider payment amounts differ", gross,
                external["amount_minor"], abs(gross - external["amount_minor"]))
        if payment["status"] != external["status"]:
            add("payment_state_mismatch", "medium", "Internal and provider payment states differ", payment["status"], external["status"])
        if payment["refunded_minor"] != external["refunded_minor"]:
            refund_delta = abs(payment["refunded_minor"] - external["refunded_minor"]) if currency == external["currency"] else 0
            add("refund_mismatch", "high", "Internal and provider refund totals differ", payment["refunded_minor"],
                external["refunded_minor"], refund_delta)
    duplicates = sum(row["received_count"] - 1 for row in events)
    if duplicates:
        add("duplicate_webhook", "low", "Repeated provider events were recorded without replaying payment state", 0, duplicates)
    if captured and not settlements:
        add("missing_settlement", "high", "Captured payment has no settlement line", net, None, net)
    if len(settlements) > 1:
        add("duplicate_settlement", "high", "Several settlement lines carry this payment ID", 1, len(settlements), net if captured else 0)
    for settlement in settlements:
        sid = settlement["id"]
        settlement_net = net
        if settlement["settled_at"]:
            recorded_refunds = sum(row["amount_minor"] for row in refunds
                                   if row["status"] == "processed" and row["occurred_at"] <= settlement["settled_at"])
            settlement_net = gross - recorded_refunds
        if not captured:
            add("unexpected_settlement", "critical", "Settlement exists for a payment that was never captured", None,
                settlement["status"], settlement["amount_minor"] if settlement["currency"] == currency else 0, sid)
        if settlement["currency"] != currency:
            add("settlement_currency_mismatch", "critical", "Payment and settlement currencies differ", currency,
                settlement["currency"], net if captured else 0, sid)
        elif settlement["amount_minor"] != settlement_net:
            add("settlement_amount_mismatch", "high", "Settlement amount differs from captured amount less refunds",
                settlement_net, settlement["amount_minor"], abs(settlement_net - settlement["amount_minor"]), sid)
        if settlement["status"] == "failed":
            add("failed_settlement", "high", "The provider reports a failed settlement", "settled", "failed",
                net if captured else 0, sid)
        elif settlement["status"] == "delayed" or (settlement["status"] != "settled" and settlement["due_at"] < now_text):
            add("delayed_settlement", "high", "The expected settlement has missed its simulated due time", "settled",
                settlement["status"], net if captured else 0, sid)
    if captured:
        if ledger is None or ledger.get("availability") == "not_found":
            add("missing_ledger", "critical", "No ledger observation is available for the captured payment", gross, None, net)
        elif ledger.get("availability") in {"unavailable", "unlinked"}:
            add("ledger_unavailable", "high", "The upstream ledger did not verify this payment",
                "verified", ledger["availability"])
        else:
            ledger_currency = ledger["currency"]
            same_currency = ledger_currency == currency
            debits, credits = ledger["debit_minor"], ledger["credit_minor"]
            if not same_currency:
                add("ledger_currency_mismatch", "critical", "Ledger and payment currencies differ", currency, ledger_currency, net)
            if debits != credits:
                # Keep both observations while booking only the internal exposure when currencies differ.
                add("unbalanced_ledger", "critical", "The ledger reference has unequal debits and credits", debits, credits,
                    abs(debits - credits) if same_currency else 0, evidence_currency=ledger_currency)
            elif same_currency and credits != gross:
                add("ledger_amount_mismatch", "critical", "Ledger capture differs from the gross payment amount",
                    gross, credits, abs(gross - credits))
    return findings


def calculate_run(conn: Connection, merchant: str, filters: dict, now: datetime, live: dict) -> dict:
    scope = payment_scope(merchant, filters)
    unfiltered_merchant = merchant if not filters else None
    payments = list(conn.execute(scope[0] + " ORDER BY p.id", scope[1]))
    provider = _related(conn, "provider_payments", scope, "occurred_at DESC, id DESC" if unfiltered_merchant else "r.occurred_at DESC, r.id DESC", merchant=unfiltered_merchant)
    settlements = _related(conn, "settlements", scope, "created_at DESC, id DESC" if unfiltered_merchant else "r.created_at DESC, r.id DESC", merchant=unfiltered_merchant)
    ledger_rows = _related(conn, "ledger_observations", scope, "observed_at DESC, reference DESC" if unfiltered_merchant else "r.observed_at DESC, r.reference DESC", merchant=unfiltered_merchant)
    intents = {row["payment_id"]: row for row in conn.execute(
        "SELECT payment_id,intent_id,status FROM ledger_link_intents WHERE merchant_id=?", (merchant,),
    )}
    duplicate_events = _related(conn, "payment_events", scope, "occurred_at, id" if unfiltered_merchant else "r.occurred_at, r.id", merchant=unfiltered_merchant)
    refunds = _related(conn, "refunds", scope, "occurred_at, id" if unfiltered_merchant else "r.occurred_at, r.id", merchant=unfiltered_merchant)
    findings = []
    matched = 0
    now_text = iso(now)
    for raw in payments:
        payment = dict(raw)
        payment_id = payment["id"]
        ledger = next((row for row in ledger_rows.get(payment_id, []) if row["reference"] == payment["ledger_ref"]), None)
        intent = intents.get(payment_id)
        if intent or (ledger and ledger["source"] == "ledger_engine"):
            intent_id = intent["intent_id"] if intent else None
            status = intent["status"] if intent else None
            key = (payment_id, payment["ledger_ref"], intent_id, status)
            # A link can change during the external read. Stored amounts cannot verify the new link.
            ledger = live[key] if key in live else {"availability": "unlinked" if status == "pending" else "unavailable"}
        payment_findings = _inspect(payment, provider.get(payment_id, []), settlements.get(payment_id, []),
                                    ledger, duplicate_events.get(payment_id, []), refunds.get(payment_id, []), now_text)
        findings.extend(payment_findings)
        matched += not payment_findings

    orphans = {}
    if "batch_id" not in filters:
        sql, params = payment_scope(merchant, filters, provider_only=True)
        for row in conn.execute(sql + " ORDER BY p.payment_id, p.occurred_at DESC, p.id DESC", params):
            orphans.setdefault(row["payment_id"], dict(row))
    for payment_id, row in orphans.items():
        findings.append({
            "payment_id": payment_id, "settlement_id": None, "kind": "unmatched_provider", "severity": "high",
            "summary": "Provider reported a payment with no internal record", "expected": "internal payment",
            "actual": row["id"], "impact_minor": row["amount_minor"] if row["status"] in CAPTURED_STATES else 0,
            "currency": row["currency"],
        })

    # Several discrepancies may describe the same rupees. Use the largest exposure for each payment/currency.
    per_payment = defaultdict(int)
    for item in findings:
        key = item["payment_id"], item["currency"]
        per_payment[key] = max(per_payment[key], item["impact_minor"])
    impact = defaultdict(int)
    for (_, currency), amount in per_payment.items():
        if amount:
            impact[currency] += amount

    run_id = "REC-" + uuid4().hex[:12].upper()
    result = {
        "merchant_id": merchant, "id": run_id, "created_at": now_text, "filters": filters,
        "scanned": len(payments) + len(orphans), "matched": matched, "discrepancy_count": len(findings),
        "impact_by_currency": dict(impact), "discrepancies": findings,
    }
    conn.execute(
        "INSERT INTO reconciliation_runs VALUES (?,?,?,?,?,?,?,?)",
        (merchant, run_id, now_text, json.dumps(filters, sort_keys=True), result["scanned"], matched,
         len(findings), json.dumps(impact, sort_keys=True)),
    )
    records = []
    for index, item in enumerate(findings, start=1):
        item["id"] = f"{run_id}-{index:04d}"
        item.update(merchant_id=merchant, run_id=run_id)
        records.append((merchant, item["id"], run_id, item["payment_id"], item["settlement_id"], item["kind"],
                        item["severity"], item["impact_minor"], item["currency"], json.dumps(item["expected"]),
                        json.dumps(item["actual"]), item["summary"]))
    if records:
        conn.executemany("INSERT INTO discrepancies VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", records)
    return result


def load_run(conn: Connection, merchant: str, run_id: str) -> dict | None:
    row = found(conn.execute("SELECT * FROM reconciliation_runs WHERE merchant_id=? AND id=?", (merchant, run_id)).fetchone())
    if row is None:
        return None
    return unpack_run(row, discrepancy_rows(conn, merchant, run_id))

