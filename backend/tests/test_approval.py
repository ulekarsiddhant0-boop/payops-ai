from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

import pytest

from app.approvals import Approvals, WorkflowError
from app.db import Database
from app.finance import Finance, FinanceError
from app.investigation import Investigations
from app.workflow_store import list_audit


@pytest.fixture
def setup_approval(tmp_path):
    db = Database(tmp_path / "approvals.db")
    db.initialize()
    finance = Finance(db)
    finance.seed("atlas", count=10)
    finance.seed("north", count=2)
    investigations = Investigations(db, finance)
    return db, finance, investigations, Approvals(db, finance)


def _proposal(investigations, question="Review settlement on PAY-1043"):
    return investigations.run("atlas", "alice", question)["approval_id"]


def test_controlled_settlement_fixes_reconciliation_and_records_audit(setup_approval):
    db, finance, investigations, approvals = setup_approval
    approval_id = _proposal(investigations)
    approval = approvals.get("atlas", approval_id)
    assert approval["status"] == "pending" and approval["impact_minor"] == 192500
    with pytest.raises(WorkflowError, match="pending"):
        approvals.execute("atlas", approval_id, "approver")
    assert finance.settlement("atlas", approval["target_id"])["status"] == "delayed"
    assert approvals.decide("atlas", approval_id, "approver", "approve")["status"] == "approved"
    result = approvals.execute("atlas", approval_id, "approver")
    assert result["status"] == "executed" and result["result"]["status"] == "settled"
    assert finance.reconcile("atlas", payment_id="PAY-1043")["discrepancies"] == []
    actions = {event["event"] for event in list_audit(db, "atlas") if event["entity_id"] == approval_id}
    assert actions == {"approval_requested", "approval_approved", "approval_executed"}


def test_foreign_approval_cannot_be_read_decided_or_executed(setup_approval):
    db, _, investigations, approvals = setup_approval
    approval_id = _proposal(investigations)
    for method, args in [
        (approvals.get, ()),
        (approvals.decide, ("bob", "approve")),
        (approvals.execute, ("bob",)),
    ]:
        with pytest.raises(WorkflowError) as caught:
            method("north", approval_id, *args)
        assert caught.value.status_code == 404
    assert approvals.list("north") == list_audit(db, "north") == []


def test_rejected_proposal_cannot_be_reused(setup_approval):
    _, finance, investigations, approvals = setup_approval
    approval_id = _proposal(investigations)
    assert approvals.decide("atlas", approval_id, "approver", "reject")["status"] == "rejected"
    with pytest.raises(WorkflowError, match="rejected"):
        approvals.execute("atlas", approval_id, "approver")
    with pytest.raises(WorkflowError, match="rejected"):
        approvals.decide("atlas", approval_id, "approver", "approve")
    assert finance.payment("atlas", "PAY-1043")["settlements"][0]["status"] == "delayed"


@pytest.mark.parametrize("approved", [False, True])
def test_expired_proposals_commit_expiry_and_do_not_execute(setup_approval, approved):
    db, _, investigations, approvals = setup_approval
    approval_id = _proposal(investigations)
    if approved:
        approvals.decide("atlas", approval_id, "approver", "approve")
    with db.transaction() as conn:
        conn.execute(
            "UPDATE approval_requests SET expires_at=? WHERE id=?", ("2020-01-01T00:00:00+00:00", approval_id)
        )
    with pytest.raises(WorkflowError, match="expired"):
        approvals.execute("atlas", approval_id, "approver")
    assert approvals.get("atlas", approval_id)["status"] == "expired"
    assert sum(event["event"] == "approval_expired" for event in list_audit(db, "atlas")) == 1


@pytest.mark.parametrize("operation", ["decide", "execute"])
def test_approval_expiry_is_checked_after_the_write_lock(setup_approval, monkeypatch, operation):
    db, finance, investigations, approvals = setup_approval
    approval_id = _proposal(investigations)
    if operation == "execute":
        approvals.decide("atlas", approval_id, "approver", "approve")
    with db.transaction() as conn:
        conn.execute(
            "UPDATE approval_requests SET expires_at=? WHERE id=?", ("2090-01-01T00:00:01+00:00", approval_id)
        )
    timestamp = "2090-01-01T00:00:00+00:00"
    transaction = db.transaction

    @contextmanager
    def transaction_after_expiry():
        nonlocal timestamp
        with transaction() as conn:
            timestamp = "2090-01-01T00:00:02+00:00"
            yield conn

    monkeypatch.setattr(db, "transaction", transaction_after_expiry)
    monkeypatch.setattr("app.approvals.now_utc", lambda: timestamp)
    args = ("approve",) if operation == "decide" else ()
    with pytest.raises(WorkflowError, match="expired"):
        getattr(approvals, operation)("atlas", approval_id, "approver", *args)
    assert finance.payment("atlas", "PAY-1043")["settlements"][0]["status"] == "delayed"
    events = [event for event in list_audit(db, "atlas") if event["event"] == "approval_expired"]
    assert len(events) == 1 and events[0]["created_at"] == timestamp


def test_concurrent_execution_of_same_approval_occurs_once(setup_approval):
    db, _, investigations, approvals = setup_approval
    approval_id = _proposal(investigations)
    approvals.decide("atlas", approval_id, "approver", "approve")

    def execute(_):
        try:
            return approvals.execute("atlas", approval_id, "approver")["status"]
        except WorkflowError as exc:
            return exc.code

    with ThreadPoolExecutor(max_workers=8) as pool:
        statuses = list(pool.map(execute, range(8)))
    assert statuses.count("executed") == 1
    assert statuses.count("approval_not_executable") == 7
    assert sum(event["event"] == "approval_executed" for event in list_audit(db, "atlas")) == 1


def test_different_approvals_do_not_repeat_settlement(setup_approval):
    _, finance, investigations, approvals = setup_approval
    first, second = _proposal(investigations), _proposal(investigations)
    for approval_id in (first, second):
        approvals.decide("atlas", approval_id, "approver", "approve")
    assert approvals.execute("atlas", first, "approver")["status"] == "executed"
    result = approvals.execute("atlas", second, "approver")
    assert result["status"] == "failed" and result["failure_code"] == "stale_target"
    assert finance.payment("atlas", "PAY-1043")["settlements"][0]["status"] == "settled"


def test_changed_provider_snapshot_blocks_execution(setup_approval):
    db, finance, investigations, approvals = setup_approval
    approval_id = _proposal(investigations)
    approvals.decide("atlas", approval_id, "approver", "approve")
    with db.transaction() as conn:
        conn.execute(
            "UPDATE provider_payments SET amount_minor = amount_minor + 1 WHERE merchant_id = ? AND payment_id = ?",
            ("atlas", "PAY-1043"),
        )
    outcome = approvals.execute("atlas", approval_id, "approver")
    assert outcome["status"] == "failed" and outcome["failure_code"] == "stale_precondition"
    assert finance.payment("atlas", "PAY-1043")["settlements"][0]["status"] == "delayed"


def test_partial_financial_operation_rolls_back_before_failed_audit(setup_approval, monkeypatch):
    _, finance, investigations, approvals = setup_approval
    approval_id = _proposal(investigations)
    original = finance.retry_settlement
    approvals.decide("atlas", approval_id, "approver", "approve")

    def partial(*args, **kwargs):
        original(*args, **kwargs)
        raise FinanceError("internal_failure", "Fixture rolls back after a write")

    monkeypatch.setattr(finance, "retry_settlement", partial)
    outcome = approvals.execute("atlas", approval_id, "approver")
    assert outcome["status"] == "failed" and outcome["failure_code"] == "internal_failure"
    assert finance.payment("atlas", "PAY-1043")["settlements"][0]["status"] == "delayed"


def test_manual_review_has_zero_financial_impact(setup_approval):
    _, finance, investigations, approvals = setup_approval
    approval_id = _proposal(investigations, "Why did PAY-1042 fail?")
    approval = approvals.decide("atlas", approval_id, "approver", "approve")
    assert approval["action"] == "flag_payment" and approval["impact_minor"] == 0
    result = approvals.execute("atlas", approval_id, "approver")
    assert result["status"] == "executed" and finance.payment("atlas", "PAY-1042")["flagged"] == 1
