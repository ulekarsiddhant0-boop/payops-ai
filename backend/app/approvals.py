import json
from datetime import datetime, timedelta
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, Field

from .domain import FinanceError
from .workflow_store import WorkflowError, append_audit, encode, list_audit, now_utc


class Proposal(BaseModel):
    payment_id: str
    target_id: str
    action: Literal["retry_settlement", "flag_payment"]
    reason: str
    risks: list[str]
    preconditions: list[str]
    impact_minor: int = Field(ge=0)
    currency: str
    evidence_ids: list[str] = Field(min_length=1)
    target_snapshot: dict[str, str | int | None]


def create_approval(conn, merchant, investigation_id, actor, proposal: Proposal, stamp: str) -> str:
    approval_id = f"APR-{uuid4().hex}"
    expires = (datetime.fromisoformat(stamp) + timedelta(hours=24)).isoformat(timespec="microseconds")
    conn.execute(
        """INSERT INTO approval_requests
           (id, merchant_id, investigation_id, payment_id, target_id, action, status, reason,
            impact_minor, currency, evidence_ids_json, risks_json, preconditions_json,
            target_snapshot_json, created_at, expires_at)
           VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            approval_id,
            merchant,
            investigation_id,
            proposal.payment_id,
            proposal.target_id,
            proposal.action,
            proposal.reason,
            proposal.impact_minor,
            proposal.currency,
            encode(proposal.evidence_ids),
            encode(proposal.risks),
            encode(proposal.preconditions),
            encode(proposal.target_snapshot),
            stamp,
            expires,
        ),
    )
    append_audit(
        conn,
        merchant,
        "approval_requested",
        "approval",
        approval_id,
        actor,
        {"action": proposal.action, "investigation_id": investigation_id},
        stamp=stamp,
    )
    return approval_id


def _public(row, *, expiry_as_of: str | None = None) -> dict:
    public = dict(row)
    if expiry_as_of and public["status"] in {"pending", "approved"} and public["expires_at"] <= expiry_as_of:
        public["status"] = "expired"
    public.pop("merchant_id", None)
    public.pop("target_snapshot_json", None)
    for key in ("evidence_ids", "risks", "preconditions", "result"):
        raw = public.pop(f"{key}_json")
        public[key] = json.loads(raw) if raw is not None else None
    return public


class Approvals:
    def __init__(self, db, finance):
        self.db = db
        self.finance = finance

    @staticmethod
    def _row(conn, merchant, approval_id):
        row = conn.execute(
            "SELECT * FROM approval_requests WHERE merchant_id = ? AND id = ?",
            (merchant, approval_id),
        ).fetchone()
        if not row:
            raise WorkflowError("approval_not_found", "Approval not found in this workspace.", 404)
        return row

    @staticmethod
    def _expire(conn, merchant, stamp, approval_id=None):
        args = (merchant, stamp)
        scope = ""
        if approval_id is not None:
            scope = " AND id = ?"
            args += (approval_id,)
        expired = conn.execute(
            """UPDATE approval_requests SET status = 'expired'
               WHERE merchant_id = ? AND expires_at <= ? AND status IN ('pending', 'approved')"""
            + scope
            + " RETURNING id",
            args,
        ).fetchall()
        for row in expired:
            append_audit(conn, merchant, "approval_expired", "approval", row["id"], "system", stamp=stamp)

    def list(self, merchant, limit=50, offset=0, *, read_only=False):
        with self.db.transaction(write=not read_only) as conn:
            stamp = now_utc()
            if not read_only:
                self._expire(conn, merchant, stamp)
            rows = conn.execute(
                """SELECT * FROM approval_requests WHERE merchant_id = ?
                   ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?""",
                (merchant, min(max(limit, 1), 250), max(offset, 0)),
            ).fetchall()
        return [_public(row, expiry_as_of=stamp if read_only else None) for row in rows]

    def get(self, merchant, approval_id, *, read_only=False):
        with self.db.transaction(write=not read_only) as conn:
            stamp = now_utc()
            if not read_only:
                self._expire(conn, merchant, stamp, approval_id)
            return _public(self._row(conn, merchant, approval_id), expiry_as_of=stamp if read_only else None)

    def decide(self, merchant, approval_id, actor, decision):
        decisions = {
            "approve": "approved",
            "reject": "rejected",
            "approved": "approved",
            "rejected": "rejected",
        }
        status = decisions.get(decision)
        if status is None:
            raise WorkflowError("invalid_decision", "Choose approve or reject.", 422)
        with self.db.transaction() as conn:
            stamp = now_utc()
            self._expire(conn, merchant, stamp, approval_id)
            updated = conn.execute(
                """UPDATE approval_requests SET status = ?, decided_at = ?, decided_by = ?
                   WHERE merchant_id = ? AND id = ? AND status = 'pending' AND expires_at > ?""",
                (status, stamp, actor, merchant, approval_id, stamp),
            )
            row = self._row(conn, merchant, approval_id)
            if updated.rowcount == 1:
                append_audit(
                    conn, merchant, f"approval_{status}", "approval", approval_id, actor, stamp=stamp
                )
                return _public(row)
        raise WorkflowError("approval_not_pending", f"Approval is {row['status']}.")

    def execute(self, merchant, approval_id, actor):
        with self.db.transaction() as conn:
            stamp = now_utc()
            self._expire(conn, merchant, stamp, approval_id)
            # The conditional update owns the approval row for the transaction, including in PostgreSQL.
            claimed = conn.execute(
                """UPDATE approval_requests SET status = 'executed', executed_at = ?, executed_by = ?
                   WHERE merchant_id = ? AND id = ? AND status = 'approved' AND expires_at > ?""",
                (stamp, actor, merchant, approval_id, stamp),
            )
            row = self._row(conn, merchant, approval_id)
            if claimed.rowcount == 1:
                conn.execute("SAVEPOINT approval_action")
                try:
                    result = self._perform(conn, merchant, row)
                except (FinanceError, WorkflowError) as error:
                    conn.execute("ROLLBACK TO SAVEPOINT approval_action")
                    conn.execute("RELEASE SAVEPOINT approval_action")
                    conn.execute(
                        "UPDATE approval_requests SET status = 'failed', failure_code = ? WHERE merchant_id = ? AND id = ?",
                        (error.code, merchant, approval_id),
                    )
                    append_audit(
                        conn,
                        merchant,
                        "approval_failed",
                        "approval",
                        approval_id,
                        actor,
                        {"action": row["action"], "code": error.code},
                        stamp=stamp,
                    )
                else:
                    conn.execute("RELEASE SAVEPOINT approval_action")
                    conn.execute(
                        "UPDATE approval_requests SET result_json = ? WHERE merchant_id = ? AND id = ?",
                        (encode(result), merchant, approval_id),
                    )
                    append_audit(
                        conn,
                        merchant,
                        "approval_executed",
                        "approval",
                        approval_id,
                        actor,
                        {"action": row["action"], "target_id": row["target_id"]},
                        stamp=stamp,
                    )
                return _public(self._row(conn, merchant, approval_id))
        raise WorkflowError("approval_not_executable", f"Approval is {row['status']}.")

    def _perform(self, conn, merchant, row):
        snapshot = json.loads(row["target_snapshot_json"])
        payment = self._locked_target(conn, "payments", merchant, row["payment_id"])
        if row["action"] == "retry_settlement":
            settlement = self._locked_target(conn, "settlements", merchant, row["target_id"])
            if (
                payment["status"] not in {"captured", "partially_refunded"}
                or any(settlement[key] != value for key, value in snapshot.items())
                or settlement["payment_id"] != payment["id"]
            ):
                raise WorkflowError("stale_target", "Settlement changed after the investigation.")
            return self.finance.retry_settlement(
                conn, merchant, row["target_id"], expected_status=snapshot["status"]
            )
        if any(payment[key] != value for key, value in snapshot.items()):
            raise WorkflowError("stale_target", "Payment changed after the investigation.")
        return self.finance.flag_payment(conn, merchant, row["payment_id"])

    def _locked_target(self, conn, table, merchant, target_id):
        lock = " FOR UPDATE" if conn.postgres else ""  # SQLite writes already use BEGIN IMMEDIATE.
        row = conn.execute(
            f"SELECT * FROM {table} WHERE merchant_id = ? AND id = ?" + lock, (merchant, target_id)
        ).fetchone()
        if not row:
            raise WorkflowError("stale_target", "The approved record is no longer available.")
        return row

    def audit(self, merchant, limit=100, offset=0):
        return list_audit(self.db, merchant, limit, offset)
