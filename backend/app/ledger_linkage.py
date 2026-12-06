"""Recoverable application linkage for bounded synthetic Go postings."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from .db import Connection, Database
from .domain import CAPTURED_STATES, found, iso, utc_now
from .ledger import LedgerUnavailable
from .workflow_store import append_audit

LEDGER_PROOF_TARGET = 24
DEMO_LEDGER_PAYMENT = "PAY-1043"
RECOVERY_WORKERS = 4
PENDING = """(i.status='pending' OR p.ledger_ref IS NULL OR p.ledger_ref<>i.upstream_reference
              OR l.reference IS NULL OR l.source<>'ledger_engine')"""


def prepare_linkage(tx: Connection, merchant: str) -> None:
    count = tx.execute(
        "SELECT COUNT(*) AS total FROM ledger_link_intents WHERE merchant_id=?", (merchant,),
    ).fetchone()["total"]
    if count >= LEDGER_PROOF_TARGET:
        return
    candidates = tx.execute(
        """SELECT p.id,p.amount_minor,p.currency,l.reference,l.source,l.observed_at
        FROM payments p JOIN ledger_observations l ON l.merchant_id=p.merchant_id AND l.reference=p.ledger_ref
            AND l.payment_id=p.id
        WHERE p.merchant_id=? AND p.status IN ('captured','partially_refunded','refunded')
            AND p.currency=l.currency AND p.amount_minor=l.debit_minor AND p.amount_minor=l.credit_minor
            AND NOT EXISTS (SELECT 1 FROM ledger_link_intents i WHERE i.merchant_id=p.merchant_id AND i.payment_id=p.id)
        ORDER BY CASE WHEN p.id=? THEN 0 ELSE 1 END, p.id
        LIMIT ?""",
        (merchant, DEMO_LEDGER_PAYMENT, LEDGER_PROOF_TARGET - count),
    ).fetchall()
    now = iso(utc_now())
    rows = [
        (merchant, row["id"], uuid4().hex, row["amount_minor"], row["currency"],
         "linked" if row["source"] == "ledger_engine" else "pending",
         row["reference"] if row["source"] == "ledger_engine" else None, now,
         row["observed_at"] if row["source"] == "ledger_engine" else None)
        for row in candidates
    ]
    if rows:
        tx.executemany(
            """INSERT INTO ledger_link_intents
            (merchant_id,payment_id,intent_id,amount_minor,currency,status,upstream_reference,created_at,linked_at)
            VALUES (?,?,?,?,?,?,?,?,?)""",
            rows,
        )


def coverage_counts(conn: Connection, merchant: str) -> dict:
    stats = conn.execute(
        """SELECT COALESCE(SUM(CASE WHEN l.source='ledger_engine' THEN 1 ELSE 0 END),0) AS linked_upstream,
            COALESCE(SUM(CASE WHEN l.source='simulation' AND i.intent_id IS NULL THEN 1 ELSE 0 END),0)
                AS synthetic_count
        FROM payments p
        LEFT JOIN ledger_observations l ON l.merchant_id=p.merchant_id AND l.reference=p.ledger_ref AND l.payment_id=p.id
        LEFT JOIN ledger_link_intents i ON i.merchant_id=p.merchant_id AND i.payment_id=p.id
        WHERE p.merchant_id=?""",
        (merchant,),
    ).fetchone()
    intents = conn.execute(
        """SELECT COUNT(*) AS target_count, MAX(i.attempted_at) AS last_attempt_at,
            COALESCE(SUM(CASE WHEN """ + PENDING + """ THEN 1 ELSE 0 END),0) AS pending_count
        FROM ledger_link_intents i JOIN payments p ON p.merchant_id=i.merchant_id AND p.id=i.payment_id
        LEFT JOIN ledger_observations l
            ON l.merchant_id=i.merchant_id AND l.reference=i.upstream_reference AND l.payment_id=i.payment_id
        WHERE i.merchant_id=?""",
        (merchant,),
    ).fetchone()
    latest = conn.execute(
        """SELECT last_error FROM ledger_link_intents WHERE merchant_id=? AND attempted_at IS NOT NULL
        ORDER BY attempted_at DESC,payment_id LIMIT 1""",
        (merchant,),
    ).fetchone()
    return {
        **dict(stats), **dict(intents), "configured_target": LEDGER_PROOF_TARGET,
        "recent_status": (latest["last_error"] or "linked") if latest is not None else None,
    }


class LedgerRecovery:
    def __init__(self, db: Database, ledger):
        self.db = db
        self.ledger = ledger

    def run(self, merchant: str, limit: int, actor: str) -> dict:
        with self.db.transaction() as tx:
            prepare_linkage(tx, merchant)
            rows = tx.execute(
                """SELECT i.* FROM ledger_link_intents i JOIN payments p ON p.merchant_id=i.merchant_id AND p.id=i.payment_id
                LEFT JOIN ledger_observations l ON l.merchant_id=i.merchant_id AND l.reference=i.upstream_reference
                    AND l.payment_id=i.payment_id
                WHERE i.merchant_id=? AND """ + PENDING + """
                ORDER BY i.attempts,CASE WHEN i.payment_id=? THEN 0 ELSE 1 END,i.payment_id LIMIT ?""",
                (merchant, DEMO_LEDGER_PAYMENT, limit),
            ).fetchall()
        if not getattr(self.ledger, "can_post", True) or not rows:
            return {"attempted": 0, "linked": 0}

        attempted = linked = 0
        with ThreadPoolExecutor(max_workers=RECOVERY_WORKERS) as workers:
            for offset in range(0, len(rows), RECOVERY_WORKERS):
                batch = rows[offset:offset + RECOVERY_WORKERS]
                results = list(workers.map(self._post, batch))
                attempted += len(batch)
                for row, (receipt, error) in zip(batch, results, strict=True):
                    if receipt is None:
                        self._record_failure(row, error)
                    elif self._finish(row, receipt, actor):
                        linked += 1
                    else:
                        self._record_failure(row, "link_conflict")
                # Stop a service-wide outage from consuming every intent in one request.
                if all(receipt is None for receipt, _ in results):
                    break
        return {"attempted": attempted, "linked": linked}

    def _post(self, row) -> tuple[dict | None, str]:
        try:
            posted = self.ledger.post(row["merchant_id"], row["payment_id"], row["amount_minor"], row["currency"])
        except LedgerUnavailable as exc:
            return None, exc.code
        if posted is None:
            return None, "provisioning_disabled"
        try:
            if (
                not all(isinstance(posted[key], str) and posted[key] for key in ("reference", "transaction_id"))
                or posted["source"] != "ledger_engine" or posted["currency"] != row["currency"]
                or type(posted["debit_minor"]) is not int or posted["debit_minor"] != row["amount_minor"]
                or type(posted["credit_minor"]) is not int or posted["credit_minor"] != row["amount_minor"]
                or row["upstream_reference"] not in {None, posted["reference"]}
            ):
                return None, "inconsistent_journal"
        except (KeyError, TypeError):
            return None, "invalid_journal"
        return posted, ""

    def _record_failure(self, row, error: str) -> None:
        with self.db.transaction() as tx:
            # A concurrent worker may have already committed the linkage.
            tx.execute(
                """UPDATE ledger_link_intents SET attempts=attempts+1,attempted_at=?,last_error=?
                WHERE intent_id=? AND (status='pending' OR NOT EXISTS (
                    SELECT 1 FROM payments p JOIN ledger_observations l
                        ON l.merchant_id=p.merchant_id AND l.payment_id=p.id AND l.reference=p.ledger_ref
                    WHERE p.merchant_id=ledger_link_intents.merchant_id AND p.id=ledger_link_intents.payment_id
                        AND l.reference=ledger_link_intents.upstream_reference AND l.source='ledger_engine'))""",
                (iso(utc_now()), error, row["intent_id"]),
            )

    def _finish(self, row, receipt: dict, actor: str) -> bool:
        merchant, payment_id = row["merchant_id"], row["payment_id"]
        reference = receipt["reference"]
        now = iso(utc_now())
        with self.db.transaction() as tx:
            current = found(tx.execute(
                """SELECT i.status,i.upstream_reference,p.ledger_ref,p.status AS payment_status,p.amount_minor,p.currency,
                    l.reference AS linked_reference,l.transaction_id AS linked_transaction
                FROM ledger_link_intents i JOIN payments p ON p.merchant_id=i.merchant_id AND p.id=i.payment_id
                LEFT JOIN ledger_observations l ON l.merchant_id=i.merchant_id AND l.payment_id=i.payment_id AND l.reference=?
                WHERE i.intent_id=?""",
                (reference, row["intent_id"]),
            ).fetchone())
            if (
                current is None or current["payment_status"] not in CAPTURED_STATES
                or current["amount_minor"] != row["amount_minor"] or current["currency"] != row["currency"]
            ):
                return False
            if current["upstream_reference"] not in {None, reference} or current["linked_transaction"] not in {
                None, receipt["transaction_id"],
            }:
                return False
            if current["status"] == "linked" and current["ledger_ref"] == current["linked_reference"] == reference:
                return False
            if current["ledger_ref"] not in {None, f"LED-{payment_id.removeprefix('PAY-')}", reference}:
                return False
            tx.execute(
                """INSERT INTO ledger_observations
                    (merchant_id,reference,payment_id,transaction_id,source,currency,debit_minor,credit_minor,observed_at)
                VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT (merchant_id,reference) DO NOTHING""",
                (merchant, reference, payment_id, receipt["transaction_id"], "ledger_engine", receipt["currency"],
                 receipt["debit_minor"], receipt["credit_minor"], now),
            )
            attached = tx.execute(
                """SELECT 1 FROM ledger_observations WHERE merchant_id=? AND reference=? AND payment_id=?
                AND transaction_id=? AND source='ledger_engine'""",
                (merchant, reference, payment_id, receipt["transaction_id"]),
            ).fetchone()
            if attached is None:
                return False
            tx.execute("UPDATE payments SET ledger_ref=? WHERE merchant_id=? AND id=?", (reference, merchant, payment_id))
            tx.execute(
                """UPDATE ledger_link_intents SET status='linked',upstream_reference=?,attempts=attempts+1,
                    attempted_at=?,linked_at=?,last_error=NULL WHERE intent_id=?""",
                (reference, now, now, row["intent_id"]),
            )
            append_audit(tx, merchant, "ledger.proof_linked", "payment", payment_id, actor, {"reference": reference})
        return True
