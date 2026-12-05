"""Tenant-scoped operations, controlled financial mutations, and reporting."""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta
from random import Random
from uuid import uuid4

from .anomalies import detect
from .db import Connection, Database
from .domain import (
    CAPTURED_STATES,

    METHODS,
    PAYMENT_TRANSITIONS,
    SETTLEMENT_TRANSITIONS,
    FinanceError,
    found,
    iso,
    transition,
    utc_now,
)
from .reconciliation import calculate_run, discrepancy_rows, load_run, normalize_filters, unpack_run
from .simulation import RESET_TABLES, SCENARIO_ALIASES, SCENARIOS, add_payment, create_merchant, inject_scenario, seed_payments
from .workflow_store import append_audit

log = logging.getLogger(__name__)
SETTLEMENT_STATES = tuple(SETTLEMENT_TRANSITIONS)
PAYMENT_STATES = tuple(PAYMENT_TRANSITIONS)
DEMO_LEDGER_PAYMENT = "PAY-1043"
DEMO_LEDGER_REFERENCE = "LED-1043"
PAYMENT_SORTS = {
    "newest": "created_at DESC, id DESC", "oldest": "created_at, id",
    "amount_desc": "amount_minor DESC, id DESC", "amount_asc": "amount_minor, id",
}


def _rows(conn: Connection, sql: str, params: tuple | list = ()) -> list[dict]:
    return [dict(row) for row in conn.execute(sql, params)]


def _payment(conn: Connection, merchant: str, payment_id: str) -> dict | None:
    return found(conn.execute("SELECT * FROM payments WHERE merchant_id=? AND id=?", (merchant, payment_id)).fetchone())


def _settlement(conn: Connection, merchant: str, settlement_id: str) -> dict | None:
    return found(conn.execute(
        """SELECT s.*, CAST(p.amount_minor - CASE WHEN s.settled_at IS NULL THEN p.refunded_minor
        ELSE COALESCE((SELECT SUM(r.amount_minor) FROM refunds r
            WHERE r.merchant_id=s.merchant_id AND r.payment_id=s.payment_id
            AND r.status='processed' AND r.occurred_at<=s.settled_at), 0) END AS BIGINT) AS expected_amount_minor,
        p.currency AS expected_currency
        FROM settlements s JOIN payments p ON s.merchant_id=p.merchant_id AND s.payment_id=p.id
        WHERE s.merchant_id=? AND s.id=?""", (merchant, settlement_id),
    ).fetchone())


def _require(row: dict | None, kind: str) -> dict:
    if row is None:
        raise FinanceError(f"{kind}_not_found", f"{kind.capitalize()} was not found", 404)
    return row


def _list(conn: Connection, table: str, filters: list[str], values: list, sort: str, limit: int, offset: int) -> dict:
    if not 1 <= limit <= 200 or offset < 0:
        raise FinanceError("invalid_pagination", "Limit must be 1–200 and offset must be non-negative")
    where = " AND ".join(filters)
    count = conn.execute(f"SELECT COUNT(*) AS total FROM {table} WHERE {where}", values).fetchone()["total"]
    items = _rows(conn, f"SELECT * FROM {table} WHERE {where} ORDER BY {sort} LIMIT ? OFFSET ?",
                  [*values, limit, offset])
    return {"items": items, "total": count, "limit": limit, "offset": offset}


def _ledger_mode(ledger) -> str:
    return getattr(ledger, "mode", "simulated")


def _unavailable(row: dict, availability: str) -> dict:
    return {
        "merchant_id": row["merchant_id"], "reference": row["reference"], "payment_id": row["payment_id"],
        "source": "ledger_engine", "availability": availability,
    }


def _live_ledger(ledger, row: dict | None) -> dict | None:
    if row is None:
        return row
    mode = _ledger_mode(ledger)
    if row["source"] == "simulation":
        if row["reference"] == DEMO_LEDGER_REFERENCE and mode == "ledger_engine":
            return _unavailable(row, "unlinked")
        return row
    if mode != "ledger_engine":
        return _unavailable(row, "unavailable")
    from .ledger import LedgerUnavailable

    try:
        observation = ledger.read(row["reference"])
    except LedgerUnavailable:
        log.warning("ledger_observation_unavailable", extra={"merchant_id": row["merchant_id"]})
        return _unavailable(row, "unavailable")
    if observation is None:
        return None
    return {**row, **observation, "availability": "verified"}


class Finance:
    def __init__(self, db: Database, ledger=None):
        self.db = db
        self.ledger = ledger

    def seed(self, merchant: str, count: int = 320, seed: int = 42, reset: bool = False, *,
             as_of: datetime | None = None, actor: str | None = None) -> dict:
        if not 1 <= count <= 10_000:
            raise FinanceError("invalid_count", "Seed count must be between 1 and 10,000")
        when = as_of or utc_now()
        with self.db.transaction() as conn:
            create_merchant(conn, merchant, when)
            exists = conn.execute("SELECT COUNT(*) AS total FROM payments WHERE merchant_id=?", (merchant,)).fetchone()["total"]
            if exists and not reset:
                result = {"merchant_id": merchant, "payments_count": exists, "count": exists, "seed": seed, "created": False}
            else:
                if reset:
                    expired = conn.execute(
                        "UPDATE approval_requests SET status='expired' WHERE merchant_id=? "
                        "AND status IN ('pending','approved') RETURNING id", (merchant,),
                    ).fetchall()
                    for row in expired:
                        append_audit(conn, merchant, "approval_expired", "approval", row["id"], "system",
                                     {"reason": "synthetic_environment_reset"})

                    for table in RESET_TABLES:
                        conn.execute(f"DELETE FROM {table} WHERE merchant_id=?", (merchant,))
                seed_payments(conn, merchant, count, seed, when)
                sample = self._ledger_candidates(conn, merchant)
                live = {row["reference"]: _live_ledger(self.ledger, row) for row in sample}
                calculate_run(conn, merchant, {}, when, live)
                result = {"merchant_id": merchant, "payments_count": count, "count": count, "seed": seed, "created": True}
            if actor:
                append_audit(conn, merchant, "simulation.seeded", "merchant", merchant, actor,
                             {"count": result["payments_count"], "seed": seed, "reset": reset, "created": result["created"]})
        if result["payments_count"] >= 2 and self.ensure_ledger_demo(merchant):
            self.reconcile(merchant)
        return result

    def _ledger_candidates(self, conn: Connection, merchant: str) -> list[dict]:
        return _rows(
            conn, """SELECT l.* FROM ledger_observations l JOIN payments p
            ON l.merchant_id=p.merchant_id AND l.payment_id=p.id AND l.reference=p.ledger_ref
            WHERE l.merchant_id=? AND (l.source='ledger_engine' OR l.reference=?)""",
            (merchant, DEMO_LEDGER_REFERENCE),
        )

    def ledger_coverage(self, merchant: str) -> dict:
        payment = self.payment(merchant, DEMO_LEDGER_PAYMENT)
        observation = payment["ledger"] if payment else None
        source = observation["source"] if observation else ("ledger_engine" if payment and payment["ledger_ref"] else None)
        status = observation.get("availability", "simulated") if observation else "missing"
        return {
            "mode": _ledger_mode(self.ledger), "sample_payment_id": DEMO_LEDGER_PAYMENT if payment else None,
            "sample_source": source, "sample_reference": payment["ledger_ref"] if payment else None,
            "sample_status": status,
        }

    def ensure_ledger_demo(self, merchant: str) -> bool:
        if _ledger_mode(self.ledger) != "ledger_engine":
            return False
        from .ledger import LedgerUnavailable

        with self.db.connect() as conn:
            payment = _payment(conn, merchant, DEMO_LEDGER_PAYMENT)
        if payment is None or payment["ledger_ref"] != DEMO_LEDGER_REFERENCE:
            return False
        try:
            posted = self.ledger.post(merchant, payment["id"], payment["amount_minor"], payment["currency"])
        except LedgerUnavailable:
            log.warning("ledger_demo_post_unavailable", extra={"merchant_id": merchant})
            return False
        if posted is None:
            return False
        with self.db.transaction() as conn:
            latest = _payment(conn, merchant, payment["id"])
            if latest is None or latest["ledger_ref"] != payment["ledger_ref"] or latest["amount_minor"] != payment["amount_minor"]:
                return False
            conn.execute(
                """INSERT INTO ledger_observations
                (merchant_id,reference,payment_id,transaction_id,source,currency,debit_minor,credit_minor,observed_at)
                VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT (merchant_id,reference) DO NOTHING""",
                (merchant, str(posted["reference"]), payment["id"], str(posted["transaction_id"]), "ledger_engine",
                 posted["currency"], posted["debit_minor"], posted["credit_minor"], iso(utc_now())),
            )
            conn.execute("UPDATE payments SET ledger_ref=? WHERE merchant_id=? AND id=?",
                         (str(posted["reference"]), merchant, payment["id"]))
            append_audit(conn, merchant, "ledger.proof_linked", "payment", payment["id"], "system",
                         {"reference": str(posted["reference"])})
        return True

    def payments(self, merchant: str, *, q: str | None = None, status: str | None = None, method: str | None = None,
                 limit: int = 25, offset: int = 0, sort: str = "newest") -> dict:
        filters = ["merchant_id=?"]
        values = [merchant]
        if status:
            if status not in PAYMENT_STATES:
                raise FinanceError("invalid_status", "Unknown payment state")
            filters.append("status=?")
            values.append(status)
        if method:
            filters.append("LOWER(method)=?")
            values.append(method.lower())
        if q:
            # Treat wildcard characters as ordinary user input.
            query = "%" + q.casefold().replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%"
            filters.append("(LOWER(id) LIKE ? ESCAPE '!' OR LOWER(order_id) LIKE ? ESCAPE '!' OR LOWER(customer_id) LIKE ? ESCAPE '!')")
            values.extend([query] * 3)
        if sort not in PAYMENT_SORTS:
            raise FinanceError("invalid_sort", "Unknown payment sort order")
        with self.db.connect() as conn:
            return _list(conn, "payments", filters, values, PAYMENT_SORTS[sort], limit, offset)

    def payment(self, merchant: str, payment_id: str) -> dict | None:
        with self.db.connect() as conn:
            payment = _payment(conn, merchant, payment_id)
            if payment is None:
                return None
            params = (merchant, payment_id)
            specs = [
                ("attempts", "payment_attempts", "attempt_no, id"),
                ("events", "payment_events", "occurred_at, id"),
                ("refunds", "refunds", "occurred_at, id"),
                ("provider_records", "provider_payments", "occurred_at DESC, id DESC"),
                ("settlements", "settlements", "created_at, id"),
            ]
            for name, table, order in specs:
                payment[name] = _rows(conn, f"SELECT * FROM {table} WHERE merchant_id=? AND payment_id=? ORDER BY {order}", params)
            for row in payment["events"]:
                row["metadata"] = json.loads(row["metadata"])
            ledger_row = found(conn.execute(
                "SELECT * FROM ledger_observations WHERE merchant_id=? AND reference=?", (merchant, payment["ledger_ref"]),
            ).fetchone())
        payment["ledger"] = _live_ledger(self.ledger, ledger_row)
        return payment

    def settlements(self, merchant: str, *, status: str | None = None, batch_id: str | None = None,
                    limit: int = 25, offset: int = 0) -> dict:
        filters = ["merchant_id=?"]
        values = [merchant]
        if status:
            if status not in SETTLEMENT_STATES:
                raise FinanceError("invalid_status", "Unknown settlement state")
            filters.append("status=?")
            values.append(status)
        if batch_id:
            filters.append("batch_id=?")
            values.append(batch_id)
        with self.db.connect() as conn:
            result = _list(conn, "settlements", filters, values, "created_at DESC, id DESC", limit, offset)
            result["items"] = [_settlement(conn, merchant, row["id"]) for row in result["items"]]
            return result

    def settlement(self, merchant: str, settlement_id: str) -> dict | None:
        with self.db.connect() as conn:
            return _settlement(conn, merchant, settlement_id)

    def reconcile(self, merchant: str, *, actor: str | None = None, **raw_filters) -> dict:
        filters = normalize_filters(raw_filters)
        with self.db.connect() as conn:
            _require(found(conn.execute("SELECT id FROM merchants WHERE id=?", (merchant,)).fetchone()), "merchant")
            upstream = self._ledger_candidates(conn, merchant)
        live = {row["reference"]: _live_ledger(self.ledger, row) for row in upstream}
        with self.db.transaction() as conn:
            run = calculate_run(conn, merchant, filters, utc_now(), live)
            if actor:
                append_audit(conn, merchant, "reconciliation.completed", "reconciliation", run["id"], actor,
                             {"scanned": run["scanned"], "discrepancy_count": run["discrepancy_count"]})
            return run

    def runs(self, merchant: str, limit: int = 25) -> list[dict]:
        with self.db.connect() as conn:
            return [
                unpack_run(row) for row in conn.execute(
                    "SELECT * FROM reconciliation_runs WHERE merchant_id=? ORDER BY created_at DESC,id DESC LIMIT ?",
                    (merchant, limit),
                )
            ]

    def run(self, merchant: str, run_id: str) -> dict | None:
        with self.db.connect() as conn:
            return load_run(conn, merchant, run_id)

    def payment_discrepancies(self, merchant: str, payment_id: str) -> list[dict]:
        with self.db.connect() as conn:
            payment = _payment(conn, merchant, payment_id)
            if payment is None:
                return []
            batches = {
                row["batch_id"] for row in conn.execute(
                    "SELECT batch_id FROM settlements WHERE merchant_id=? AND payment_id=?", (merchant, payment_id),
                )
            }
            runs = conn.execute(
                "SELECT * FROM reconciliation_runs WHERE merchant_id=? ORDER BY created_at DESC,id DESC", (merchant,),
            )
            for raw in runs:
                run = unpack_run(raw)
                filters = run["filters"]
                if (
                    filters.get("payment_id", payment_id) == payment_id
                    and ("batch_id" not in filters or filters["batch_id"] in batches)
                    and ("start" not in filters or filters["start"] <= payment["created_at"])
                    and ("end" not in filters or payment["created_at"] < filters["end"])
                ):
                    return discrepancy_rows(conn, merchant, run["id"], payment_id)
            return []

    def anomalies(self, merchant: str) -> list[dict]:
        with self.db.connect() as conn:
            return detect(conn, merchant, utc_now())

    def overview(self, merchant: str) -> dict:
        now = utc_now()
        periods = [(now - timedelta(days=index)).date().isoformat() for index in reversed(range(8))]
        with self.db.connect() as conn:
            source = found(conn.execute("SELECT * FROM merchants WHERE id=?", (merchant,)).fetchone())
            _require(source, "merchant")
            currency = source["currency"]
            payments = _rows(
                conn, """SELECT status,method,currency,COUNT(*) AS count,SUM(amount_minor) AS amount FROM payments
                WHERE merchant_id=? GROUP BY status,method,currency""", (merchant,),
            )
            settlements = _rows(
                conn, """SELECT status,currency,COUNT(*) AS count,SUM(amount_minor) AS amount FROM settlements
                WHERE merchant_id=? GROUP BY status,currency""", (merchant,),
            )
            days = _rows(
                conn, """SELECT substr(created_at,1,10) AS date,status,currency,COUNT(*) AS count,SUM(amount_minor) AS amount
                FROM payments WHERE merchant_id=? AND created_at>=? GROUP BY substr(created_at,1,10),status,currency""",
                (merchant, periods[0]),
            )
            recent = _rows(
                conn, "SELECT * FROM payments WHERE merchant_id=? ORDER BY created_at DESC,id DESC LIMIT 6", (merchant,),
            )
            last_run = conn.execute(
                "SELECT * FROM reconciliation_runs WHERE merchant_id=? AND filters='{}' ORDER BY created_at DESC,id DESC LIMIT 1",
                (merchant,),
            ).fetchone()
            latest = unpack_run(last_run) if last_run else None
            anomalies = detect(conn, merchant, now)
        successful = [row for row in payments if row["status"] in CAPTURED_STATES]
        failed = sum(row["count"] for row in payments if row["status"] == "failed")
        pending = [row for row in settlements if row["status"] != "settled"]
        grouped = {}
        for row in days:
            grouped.setdefault(row["date"], []).append(row)
        chart = []
        for date in periods:
            rows = grouped.get(date, [])
            captures = [row for row in rows if row["status"] in CAPTURED_STATES]
            daily_count = sum(row["count"] for row in rows)
            chart.append({
                "date": date, "count": daily_count, "failed": sum(row["count"] for row in rows if row["status"] == "failed"),
                "volume_minor": sum(int(row["amount"]) for row in captures if row["currency"] == currency),
                "success_rate": round(100 * sum(row["count"] for row in captures) / max(daily_count, 1), 2),
            })
        methods = [
            {"method": method, "count": sum(row["count"] for row in payments if row["method"] == method),
             "volume_minor": sum(int(row["amount"]) for row in successful if row["method"] == method and row["currency"] == currency)}
            for method in METHODS
        ]
        health = {state: sum(row["count"] for row in settlements if row["status"] == state) for state in SETTLEMENT_STATES}
        total = sum(row["count"] for row in payments)
        succeeded = sum(row["count"] for row in successful)
        volume = sum(int(row["amount"]) for row in successful if row["currency"] == currency)
        pending_amount = sum(int(row["amount"]) for row in pending if row["currency"] == currency)
        return {
            "merchant_id": merchant, "merchant_name": source["name"], "currency": currency,
            "total_volume_minor": volume, "successful_payments": succeeded,
            "success_rate": round(100 * succeeded / max(total, 1), 2),
            "failed_payments": failed, "failure_rate": round(100 * failed / max(total, 1), 2),
            "payments_count": total, "pending_settlements": pending_amount, "pending_settlement_minor": pending_amount,
            "pending_settlement_count": sum(row["count"] for row in pending),
            "discrepancy_count": latest["discrepancy_count"] if latest else 0,
            "chart": chart, "trends": chart, "methods": methods, "settlement_health": health, "anomalies": anomalies,
            "recent_payments": recent,
            "reconciliation": latest,
        }

    def inject(self, merchant: str, scenario: str, seed: int | None = None, *, actor: str | None = None) -> dict:
        scenario = SCENARIO_ALIASES.get(scenario, scenario)
        if scenario not in SCENARIOS:
            raise FinanceError("invalid_scenario", "Unknown synthetic incident")
        with self.db.transaction() as conn:
            result = inject_scenario(conn, merchant, scenario, seed)
            if actor:
                append_audit(conn, merchant, "simulation.incident_injected", "merchant", merchant, actor, result)
            return result

    def create_payment(self, merchant: str, *, amount_minor: int, currency: str, method: str, idempotency_key: str,
                       actor: str | None = None) -> dict:
        if (
            type(amount_minor) is not int or not 1 <= amount_minor <= 1_000_000_000_000
            or currency != "INR" or method not in METHODS or not 1 <= len(idempotency_key) <= 128
        ):
            raise FinanceError("invalid_payment", "A positive integer INR amount, supported method, and idempotency key are required")
        payload = json.dumps([amount_minor, currency, method])
        with self.db.transaction() as conn:
            _require(found(conn.execute("SELECT id FROM merchants WHERE id=?", (merchant,)).fetchone()), "merchant")
            existing = found(conn.execute(
                "SELECT * FROM payment_requests WHERE merchant_id=? AND idempotency_key=?", (merchant, idempotency_key),
            ).fetchone())
            if existing:
                if existing["fingerprint"] != payload:
                    raise FinanceError("idempotency_conflict", "The key already belongs to a different payment request", 409)
                return _payment(conn, merchant, existing["payment_id"])
            payment_id = "PAY-" + uuid4().hex[:12].upper()
            add_payment(conn, merchant, payment_id, "created_payment", utc_now(), Random(payment_id),
                        force_amount=amount_minor, force_method=method)
            conn.execute("INSERT INTO payment_requests VALUES (?,?,?,?)", (merchant, idempotency_key, payment_id, payload))
            if actor:
                append_audit(conn, merchant, "payment.created", "payment", payment_id, actor)
            return _payment(conn, merchant, payment_id)

    def process_webhook(
        self, merchant: str, payment_id: str, *, provider_event_id: str, status: str, occurred_at: datetime,
        reason: str | None = None, metadata: dict | None = None, actor: str | None = None,
    ) -> dict:
        if status not in {"created", "authorized", "captured", "failed"} or not 1 <= len(provider_event_id) <= 128:
            raise FinanceError("invalid_webhook", "A known provider payment state and event identifier are required")
        try:
            when = iso(occurred_at)
            payload = json.dumps(metadata or {}, sort_keys=True, allow_nan=False)
        except (ValueError, TypeError) as exc:
            raise FinanceError("invalid_webhook", "Webhook time and metadata must have valid values") from exc
        if len(payload) > 4_096 or (reason and len(reason) > 120):
            raise FinanceError("invalid_webhook", "Webhook metadata or reason exceeds the allowed length")
        with self.db.transaction() as conn:
            payment = _require(_payment(conn, merchant, payment_id), "payment")
            existing = found(conn.execute(
                "SELECT * FROM payment_events WHERE merchant_id=? AND provider_event_id=?", (merchant, provider_event_id),
            ).fetchone())
            if existing:
                if (
                    existing["payment_id"], existing["status"], existing["occurred_at"], existing["reason"], existing["metadata"]
                ) != (payment_id, status, when, reason, payload):
                    raise FinanceError("idempotency_conflict", "The provider event ID was already used for another payload", 409)
                conn.execute("UPDATE payment_events SET received_count=received_count+1 WHERE merchant_id=? AND id=?",
                             (merchant, existing["id"]))
                if actor:
                    append_audit(conn, merchant, "webhook.repeated", "payment", payment_id, actor,
                                 {"event_id": existing["id"], "status": status})
                return {"payment": payment, "event_id": existing["id"], "duplicate": True, "applied": bool(existing["applied"])}
            applied = when >= payment["updated_at"] and status != payment["status"]
            event_id = "WEB-" + uuid4().hex[:12].upper()
            if applied:
                transition(PAYMENT_TRANSITIONS, payment["status"], status)
                reference = payment["ledger_ref"]
                if status == "captured":
                    reference = "LED-" + payment_id.removeprefix("PAY-")
                    conn.execute(
                        "INSERT INTO ledger_observations VALUES (?,?,?,?,?,?,?,?,?)",
                        (merchant, reference, payment_id, None, "simulation", payment["currency"],
                         payment["amount_minor"], payment["amount_minor"], when),
                    )
                conn.execute(
                    "UPDATE payments SET status=?,updated_at=?,ledger_ref=? WHERE merchant_id=? AND id=?",
                    (status, when, reference, merchant, payment_id),
                )
                conn.execute("UPDATE provider_payments SET status=?,occurred_at=? WHERE merchant_id=? AND payment_id=?",
                             (status, when, merchant, payment_id))
                conn.execute("UPDATE payment_attempts SET status=?,error_code=?,occurred_at=? "
                             "WHERE merchant_id=? AND payment_id=? AND attempt_no=1",
                             (status, reason if status == "failed" else None, when, merchant, payment_id))
                payment.update(status=status, updated_at=when, ledger_ref=reference)
            conn.execute(
                """INSERT INTO payment_events
                (merchant_id,id,payment_id,provider_event_id,event_type,status,occurred_at,reason,received_count,metadata,applied)
                VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (merchant, event_id, payment_id, provider_event_id, f"payment.{status}", status, when, reason, 1, payload, int(applied)),
            )
            if actor:
                append_audit(conn, merchant, "webhook.recorded", "payment", payment_id, actor,
                             {"event_id": event_id, "status": status, "applied": applied})
            return {"payment": payment, "event_id": event_id, "duplicate": False, "applied": applied}

    def retry_settlement(self, tx: Connection, merchant: str, settlement_id: str, expected_status: str = "delayed") -> dict:
        settlement = _require(_settlement(tx, merchant, settlement_id), "settlement")
        if settlement["status"] != expected_status or settlement["status"] not in {"delayed", "failed"}:
            raise FinanceError("stale_precondition", "The settlement is no longer eligible for this retry", 409)
        payment = _require(_payment(tx, merchant, settlement["payment_id"]), "payment")
        related_count = tx.execute(
            "SELECT COUNT(*) AS total FROM settlements WHERE merchant_id=? AND payment_id=?", (merchant, payment["id"]),
        ).fetchone()["total"]
        if (
            related_count != 1
            or payment["status"] not in CAPTURED_STATES
            or settlement["currency"] != payment["currency"]
            or settlement["amount_minor"] != payment["amount_minor"] - payment["refunded_minor"]
        ):
            raise FinanceError("stale_precondition", "Settlement no longer agrees with the captured payment and its refunds", 409)
        provider = _rows(tx, "SELECT * FROM provider_payments WHERE merchant_id=? AND payment_id=?",
                         (merchant, payment["id"]))
        if len(provider) != 1 or any(provider[0][field] != payment[field]
                                     for field in ("amount_minor", "currency", "status", "refunded_minor")):
            raise FinanceError("stale_precondition", "The current provider payment disagrees with the captured payment", 409)
        ledger_row = found(tx.execute(
            "SELECT * FROM ledger_observations WHERE merchant_id=? AND reference=?", (merchant, payment["ledger_ref"]),
        ).fetchone())
        verified = _live_ledger(self.ledger, ledger_row)
        if verified is None or verified.get("availability") in {"unavailable", "unlinked"}:
            raise FinanceError("ledger_unavailable", "Current settlement execution requires verified ledger evidence", 503)
        if (verified["currency"], verified["debit_minor"], verified["credit_minor"]) != (
            payment["currency"], payment["amount_minor"], payment["amount_minor"]
        ):
            raise FinanceError("stale_precondition", "Current ledger entries disagree with the captured payment", 409)
        transition(SETTLEMENT_TRANSITIONS, settlement["status"], "processing")
        transition(SETTLEMENT_TRANSITIONS, "processing", "settled")
        now = iso(utc_now())
        tx.execute("UPDATE settlements SET status='settled',settled_at=?,updated_at=? WHERE merchant_id=? AND id=?",
                   (now, now, merchant, settlement_id))
        return _settlement(tx, merchant, settlement_id)

    def flag_payment(self, tx: Connection, merchant: str, payment_id: str) -> dict:
        payment = _require(_payment(tx, merchant, payment_id), "payment")
        if payment["flagged"]:
            raise FinanceError("stale_precondition", "Payment is already flagged for manual review", 409)
        tx.execute("UPDATE payments SET flagged=1 WHERE merchant_id=? AND id=?", (merchant, payment_id))
        payment["flagged"] = 1
        return payment

    def refund(self, tx: Connection, merchant: str, payment_id: str, amount_minor: int, idempotency_key: str) -> dict:
        if type(amount_minor) is not int or amount_minor <= 0 or not 1 <= len(idempotency_key) <= 128:
            raise FinanceError("invalid_refund", "A positive integer refund amount and idempotency key are required")
        payment = _require(_payment(tx, merchant, payment_id), "payment")
        existing = found(tx.execute(
            "SELECT * FROM refunds WHERE merchant_id=? AND idempotency_key=?", (merchant, idempotency_key),
        ).fetchone())
        if existing:
            if existing["payment_id"] != payment_id or existing["amount_minor"] != amount_minor:
                raise FinanceError("idempotency_conflict", "The key already belongs to a different refund request", 409)
            return existing
        refunded = payment["refunded_minor"] + amount_minor
        if refunded > payment["amount_minor"]:
            raise FinanceError("refund_exceeds_capture", "The refund exceeds the unrefunded captured amount", 409)
        status = "refunded" if refunded == payment["amount_minor"] else "partially_refunded"
        transition(PAYMENT_TRANSITIONS, payment["status"], status)
        now = iso(utc_now())
        refund_id = "RFD-" + uuid4().hex[:12].upper()
        tx.execute("INSERT INTO refunds VALUES (?,?,?,?,?,?,?,?)",
                   (merchant, refund_id, payment_id, amount_minor, payment["currency"], "processed", idempotency_key, now))
        tx.execute("UPDATE payments SET refunded_minor=?,status=?,updated_at=? WHERE merchant_id=? AND id=?",
                   (refunded, status, now, merchant, payment_id))
        tx.execute("UPDATE provider_payments SET refunded_minor=?,status=? WHERE merchant_id=? AND payment_id=?",
                   (refunded, status, merchant, payment_id))
        return found(tx.execute("SELECT * FROM refunds WHERE merchant_id=? AND id=?", (merchant, refund_id)).fetchone())


