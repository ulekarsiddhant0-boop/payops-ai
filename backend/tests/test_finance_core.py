from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
import os
from threading import Lock
from uuid import uuid4

import pytest

from app.anomalies import detect
from app.db import Database
from app.domain import PAYMENT_TRANSITIONS, SETTLEMENT_TRANSITIONS, transition
from app.finance import Finance, FinanceError
from app.ledger import LedgerUnavailable
from app.ledger_linkage import LedgerRecovery
from app.workflow_store import list_audit

ANCHOR = datetime(2026, 10, 10, 12, tzinfo=UTC)
DEMO = "merchant_demo"


@pytest.fixture
def finance(tmp_path):
    db = Database(tmp_path / "payops.sqlite")
    db.initialize()
    instance = Finance(db)
    instance.seed(DEMO, 24, as_of=ANCHOR)
    yield instance
    db.close()


@pytest.mark.parametrize(("current", "target"), [
    ("created", "authorized"), ("created", "failed"), ("authorized", "captured"),
    ("authorized", "failed"), ("captured", "partially_refunded"), ("captured", "refunded"),
    ("partially_refunded", "partially_refunded"), ("partially_refunded", "refunded"),
])
def test_allowed_payment_transitions(current, target):
    transition(PAYMENT_TRANSITIONS, current, target)


@pytest.mark.parametrize(("current", "target"), [
    ("created", "captured"), ("failed", "authorized"), ("refunded", "captured"),
    ("captured", "failed"), ("authorized", "refunded"), ("created", "created"),
])
def test_reject_invalid_payment_transitions(current, target):
    with pytest.raises(FinanceError, match="Cannot transition"):
        transition(PAYMENT_TRANSITIONS, current, target)


@pytest.mark.parametrize(("current", "target"), [("settled", "delayed"), ("delayed", "settled"), ("pending", "settled")])
def test_settlement_transitions_require_processing(current, target):
    with pytest.raises(FinanceError, match="Cannot transition"):
        transition(SETTLEMENT_TRANSITIONS, current, target)


@pytest.mark.parametrize(("payment_id", "kinds"), [
    ("PAY-1042", set()),
    ("PAY-1043", {"delayed_settlement"}),
    ("PAY-1044", {"missing_settlement"}),
    ("PAY-1045", {"settlement_amount_mismatch"}),
    ("PAY-1046", {"duplicate_webhook"}),
    ("PAY-1047", {"unbalanced_ledger"}),
    ("PAY-1048", {"payment_state_mismatch", "refund_mismatch"}),
    ("PAY-1049", set()),
    ("PAY-1051", {"settlement_currency_mismatch"}),
])
def test_seeded_reconciliation_rules(finance, payment_id, kinds):
    run = finance.reconcile(DEMO, payment_id=payment_id)
    assert run["scanned"] == 1
    assert {issue["kind"] for issue in run["discrepancies"]} == kinds
    assert run["matched"] == int(not kinds)
    assert finance.run(DEMO, run["id"]) == run


def test_reconciliation_limits_and_scoped_history(finance):
    delayed = finance.payment(DEMO, "PAY-1043")["settlements"][0]
    assert finance.reconcile(DEMO, batch_id=delayed["batch_id"])["scanned"] < 24
    assert finance.reconcile(DEMO, date_from="2026-10-12")["scanned"] == 0
    assert finance.reconcile(DEMO, start="2026-10-10", end="2026-10-10")["scanned"] > 1
    with pytest.raises(FinanceError, match="start date"):
        finance.reconcile(DEMO, start="2026-10-12", end="2026-10-10")
    assert finance.payment_discrepancies(DEMO, "PAY-1043")[0]["kind"] == "delayed_settlement"


def test_reconciliation_uses_single_exposure_for_overlapping_findings(finance):
    with finance.db.transaction() as tx:
        tx.execute("DELETE FROM ledger_observations WHERE merchant_id=? AND payment_id=?", (DEMO, "PAY-1043"))
    run = finance.reconcile(DEMO, payment_id="PAY-1043")
    assert {issue["kind"] for issue in run["discrepancies"]} == {"missing_ledger", "delayed_settlement"}
    assert run["impact_by_currency"] == {"INR": 192_500}
    assert all(type(issue["impact_minor"]) is int for issue in run["discrepancies"])


def test_unbalanced_ledger_in_another_currency_keeps_evidence_and_exposure_separate(finance):
    payment_id = "PAY-1047"
    payment = finance.payment(DEMO, payment_id)
    with finance.db.transaction() as tx:
        tx.execute("UPDATE ledger_observations SET currency='USD' WHERE merchant_id=? AND payment_id=?", (DEMO, payment_id))
    run = finance.reconcile(DEMO, payment_id=payment_id)
    issues = {row["kind"]: row for row in run["discrepancies"]}
    assert set(issues) == {"unbalanced_ledger", "ledger_currency_mismatch"}
    imbalance = issues["unbalanced_ledger"]
    assert imbalance["currency"] == "USD" and imbalance["impact_minor"] == 0
    assert (imbalance["expected"], imbalance["actual"]) == (payment["ledger"]["debit_minor"], payment["ledger"]["credit_minor"])
    assert run["impact_by_currency"] == {"INR": payment["amount_minor"]}


def test_retries_delayed_settlement_and_keeps_prior_reconciliation(finance):
    first = finance.reconcile(DEMO, payment_id="PAY-1043")
    with finance.db.transaction() as tx:
        corrected = finance.retry_settlement(tx, DEMO, "STL-1043")
    assert corrected["status"] == "settled"
    assert corrected["settled_at"] is not None
    with finance.db.transaction() as tx, pytest.raises(FinanceError, match="no longer eligible"):
        finance.retry_settlement(tx, DEMO, "STL-1043")
    new_run = finance.reconcile(DEMO, payment_id="PAY-1043")
    assert new_run["matched"] == 1
    assert finance.payment_discrepancies(DEMO, "PAY-1043") == []
    assert finance.run(DEMO, first["id"])["discrepancy_count"] == 1


def test_settlement_retry_rejects_conflicting_amount(finance):
    with finance.db.transaction() as tx:
        tx.execute("UPDATE settlements SET amount_minor=49 WHERE merchant_id=? AND id=?", (DEMO, "STL-1043"))
    with finance.db.transaction() as tx, pytest.raises(FinanceError, match="no longer agrees"):
        finance.retry_settlement(tx, DEMO, "STL-1043")
    assert finance.settlement(DEMO, "STL-1043")["status"] == "delayed"


def test_tenant_boundaries_and_supported_sorting(finance):
    finance.seed("merchant_2", 2, as_of=ANCHOR)
    assert finance.payment("merchant_2", "PAY-1044") is None
    assert finance.settlement("merchant_2", "STL-1045") is None
    assert finance.payment("missing", "PAY-1042") is None
    assert finance.payments(DEMO, q="%")["total"] == 0
    assert finance.payments(DEMO, q="pay-1042")["items"][0]["status"] == "failed"
    page = finance.payments(DEMO, sort="amount_asc", limit=5, offset=1)
    amounts = [row["amount_minor"] for row in page["items"]]
    assert amounts == sorted(amounts)
    assert len(amounts) == 5 and page["total"] == 24
    child_run = finance.reconcile("merchant_2")
    assert finance.run(DEMO, child_run["id"]) is None


def test_seed_is_deterministic_and_tenant_reset_is_scoped(finance):
    original = finance.payment(DEMO, "PAY-1045")
    finance.seed("other", 3, 99, as_of=ANCHOR)
    seeded = finance.seed(DEMO, 9, 42, reset=True, as_of=ANCHOR)
    assert seeded["payments_count"] == 9
    assert original == finance.payment(DEMO, "PAY-1045")
    assert finance.payments("other")["total"] == 3
    assert finance.seed(DEMO, 1, 100)["created"] is False
    assert finance.payments(DEMO)["total"] == 9


@pytest.mark.parametrize(("scenario", "kind"), [
    ("provider_duplicate", "duplicate_provider"), ("missing_provider", "missing_provider"),
    ("unmatched_provider", "unmatched_provider"), ("duplicate_refund", "duplicate_webhook"),
])
def test_incident_injection_changes_source_records(finance, scenario, kind):
    incident = finance.inject(DEMO, scenario, seed=4)
    run = finance.reconcile(DEMO, payment_id=incident["payment_id"])
    assert {issue["kind"] for issue in run["discrepancies"]} == {kind}


def test_anomaly_detection_uses_merchant_baselines(finance):
    finance.seed("comparison", 320, as_of=ANCHOR)
    with finance.db.connect() as tx:
        results = detect(tx, "comparison", ANCHOR + timedelta(minutes=1))
        empty = detect(tx, "empty", ANCHOR + timedelta(minutes=1))
    failure = [row for row in results if row["kind"] == "failure_spike"][0]
    assert failure["observed"] > failure["threshold"] > failure["baseline"]
    assert len(failure["series"]) == 8
    assert empty == []


def test_overview_aggregates_exact_amounts_and_keeps_the_recent_limit(finance):
    overview = finance.overview(DEMO)
    rows = finance.payments(DEMO, limit=100)["items"]
    captured = [row for row in rows if row["status"] in {"captured", "partially_refunded", "refunded"}]
    assert overview["total_volume_minor"] == sum(row["amount_minor"] for row in captured)
    assert overview["successful_payments"] == len(captured)
    assert overview["failed_payments"] == sum(row["status"] == "failed" for row in rows)
    assert overview["recent_payments"] == rows[:6]
    assert overview["pending_settlements"] == 192_500
    assert len(overview["chart"]) == 8


def _created(instance, key="same-request"):
    return instance.create_payment(DEMO, amount_minor=20_000, currency="INR", method="UPI", idempotency_key=key)


def test_concurrent_identical_payment_requests_share_one_id(finance):
    with ThreadPoolExecutor(max_workers=8) as workers:
        payments = list(workers.map(lambda _: _created(finance), range(12)))
    assert len({row["id"] for row in payments}) == 1
    assert finance.payments(DEMO)["total"] == 25
    with pytest.raises(FinanceError) as caught:
        finance.create_payment(DEMO, amount_minor=10_000, currency="INR", method="UPI", idempotency_key="same-request")
    assert caught.value.code == "idempotency_conflict"


def test_concurrent_duplicate_webhook_replays_once(finance):
    payment = _created(finance)
    event_time = datetime.now(UTC)
    def authorize(_):
        return finance.process_webhook(DEMO, payment["id"], provider_event_id="DUP-AUTH", status="authorized",
                                       occurred_at=event_time)
    with ThreadPoolExecutor(max_workers=8) as workers:
        responses = list(workers.map(authorize, range(15)))
    assert sum(not result["duplicate"] for result in responses) == 1
    current = finance.payment(DEMO, payment["id"])
    assert current["status"] == "authorized"
    stored = [event for event in current["events"] if event["provider_event_id"] == "DUP-AUTH"]
    assert len(stored) == 1 and stored[0]["received_count"] == 15
    with pytest.raises(FinanceError) as caught:
        finance.process_webhook(DEMO, payment["id"], provider_event_id="DUP-AUTH", status="failed", occurred_at=event_time)
    assert caught.value.code == "idempotency_conflict"


def test_out_of_order_and_conflicting_webhook_transitions(finance):
    payment = _created(finance)
    event_time = datetime.now(UTC)
    for status in ("authorized", "captured"):
        finance.process_webhook(DEMO, payment["id"], provider_event_id=status, status=status, occurred_at=event_time)
    old = finance.process_webhook(
        DEMO, payment["id"], provider_event_id="old-created", status="created", occurred_at=event_time - timedelta(seconds=10),
    )
    assert not old["applied"]
    with pytest.raises(FinanceError) as caught:
        finance.process_webhook(
            DEMO, payment["id"], provider_event_id="late-failed", status="failed", occurred_at=event_time + timedelta(seconds=1),
        )
    assert caught.value.code == "invalid_transition"
    current = finance.payment(DEMO, payment["id"])
    assert current["status"] == "captured"
    assert current["ledger"]["debit_minor"] == current["ledger"]["credit_minor"] == 20_000


def test_competing_capture_and_failure_are_exclusive(finance):
    payment = _created(finance)
    event_time = datetime.now(UTC)
    finance.process_webhook(DEMO, payment["id"], provider_event_id="auth", status="authorized", occurred_at=event_time)

    def apply(status):
        try:
            return finance.process_webhook(DEMO, payment["id"], provider_event_id=status, status=status, occurred_at=event_time)
        except FinanceError as exc:
            return exc.code
    with ThreadPoolExecutor(max_workers=2) as executor:
        captured, failed = executor.map(apply, ("captured", "failed"))
    assert sum(isinstance(result, dict) for result in (captured, failed)) == 1
    established = finance.payment(DEMO, payment["id"])
    assert established["status"] in {"captured", "failed"}
    assert bool(established["ledger"]) == (established["status"] == "captured")


def test_refund_idempotency_and_historical_settlement_amount(finance):
    payment = finance.payment(DEMO, "PAY-1046")
    with finance.db.transaction() as tx:
        refunded = finance.refund(tx, DEMO, payment["id"], 100, "refund-once")
        repeat = finance.refund(tx, DEMO, payment["id"], 100, "refund-once")
    assert refunded == repeat
    assert finance.payment(DEMO, payment["id"])["refunded_minor"] == 100
    with finance.db.transaction() as tx, pytest.raises(FinanceError) as caught:
        finance.refund(tx, DEMO, payment["id"], payment["amount_minor"], "wholly-refund")
    assert caught.value.code == "refund_exceeds_capture"
    issues = finance.reconcile(DEMO, payment_id=payment["id"])["discrepancies"]
    assert {issue["kind"] for issue in issues} == {"duplicate_webhook"}
    settlement = finance.settlement(DEMO, payment["settlements"][0]["id"])
    assert settlement["expected_amount_minor"] == settlement["amount_minor"] == payment["amount_minor"]


def test_failed_settlement_connection_rolls_back(finance):
    with pytest.raises(RuntimeError), finance.db.transaction() as tx:
        finance.retry_settlement(tx, DEMO, "STL-1043")
        raise RuntimeError("simulated interruption")
    assert finance.settlement(DEMO, "STL-1043")["status"] == "delayed"


def test_postgres_migrations_persistence_and_locking():
    if not (dsn := os.getenv("PAYOPS_TEST_POSTGRES")):
        pytest.skip("PAYOPS_TEST_POSTGRES is required")
    db = Database(dsn)
    db.initialize()
    tenant = f"test_{uuid4().hex}"
    instance = Finance(db)
    instance.seed(tenant, 10, as_of=ANCHOR)
    independent_db = Database(dsn)
    try:
        assert Finance(independent_db).payment(tenant, "PAY-1042")["status"] == "failed"
    finally:
        independent_db.close()
    assert instance.overview(tenant)["pending_settlements"] == 192_500
    with db.connect() as first, db.connect() as second:
        pids = {connection.execute("SELECT pg_backend_pid() AS pid").fetchone()["pid"] for connection in (first, second)}
    assert len(pids) == 2
    with db.connect() as reused:
        assert reused.execute("SELECT pg_backend_pid() AS pid").fetchone()["pid"] in pids

    def patch(_):
        try:
            with db.transaction() as tx:
                return instance.retry_settlement(tx, tenant, "STL-1043")["status"]
        except FinanceError as exc:
            return exc.code
    with ThreadPoolExecutor(max_workers=4) as workers:
        assert sorted(workers.map(patch, range(4))) == ["settled", "stale_precondition", "stale_precondition", "stale_precondition"]
    assert instance.reconcile(tenant, payment_id="PAY-1043")["matched"] == 1
    db.close()


class ControlledLedger:
    mode = "ledger_engine"

    def __init__(self):
        self.connected = False
        self.records = {}
        self.lock = Lock()
        self.lose_response = False

    def post(self, merchant, payment_id, amount_minor, currency):
        if not self.connected:
            raise LedgerUnavailable("Simulated transport failure")
        reference = f"ext-transfer-{merchant}-{payment_id}-{amount_minor}-{currency}"
        with self.lock:
            record = self.records.setdefault(reference, {
                "reference": reference, "transaction_id": f"journal-{reference}",
                "source": self.mode, "currency": currency, "debit_minor": amount_minor, "credit_minor": amount_minor,
            })
            if self.lose_response:
                self.lose_response = False
                raise LedgerUnavailable("Response lost after a committed upstream journal")
        return record

    def read(self, reference):
        if not self.connected:
            raise LedgerUnavailable("Simulated transport failure")
        return self.records.get(reference)


def test_configured_unlinked_ledger_is_explicit_until_recovered(finance):
    client = ControlledLedger()
    configured = Finance(finance.db, client)
    assert configured.ensure_ledger_demo(DEMO) is False
    coverage = configured.ledger_coverage(DEMO)
    assert coverage["sample_status"] == "unlinked"
    assert coverage["sample_reference"] is None
    assert "debit_minor" not in configured.payment(DEMO, "PAY-1043")["ledger"]
    run = configured.reconcile(DEMO, payment_id="PAY-1043")
    assert {issue["kind"] for issue in run["discrepancies"]} == {"ledger_unavailable", "delayed_settlement"}

    client.connected = True
    assert configured.ensure_ledger_demo(DEMO) is True
    assert configured.ensure_ledger_demo(DEMO) is False
    assert configured.ledger_coverage(DEMO)["sample_status"] == "verified"
    assert configured.payment(DEMO, "PAY-1043")["ledger"]["credit_minor"] == 192_500
    assert {entry["event"] for entry in list_audit(finance.db, DEMO)} == {"ledger.proof_linked"}


def test_outage_never_uses_stored_external_proof_for_retry(finance):
    client = ControlledLedger()
    configured = Finance(finance.db, client)
    client.connected = True
    assert configured.ensure_ledger_demo(DEMO) is True
    client.connected = False
    proof = configured.payment(DEMO, "PAY-1043")["ledger"]
    assert proof["availability"] == "unavailable"
    assert proof["provenance"] == "upstream_unavailable"
    assert proof["cached_observation"]["provenance"] == "cached_upstream"
    assert "debit_minor" not in proof["cached_observation"]
    assert "debit_minor" not in proof
    assert finance.payment(DEMO, "PAY-1043")["ledger"]["availability"] == "unavailable"
    with pytest.raises(FinanceError) as caught, finance.db.transaction() as tx:
        configured.retry_settlement(tx, DEMO, "STL-1043")
    assert caught.value.code == "ledger_unavailable"
    assert configured.settlement(DEMO, "STL-1043")["status"] == "delayed"


def test_go_coverage_is_bounded_per_merchant_and_excludes_inconsistent_fixtures(finance):
    client = ControlledLedger()
    client.connected = True
    configured = Finance(finance.db, client)
    for merchant in ("north", "south"):
        configured.seed(merchant, 60, as_of=ANCHOR)
        coverage = configured.ledger_coverage(merchant)
        assert coverage["target_count"] == coverage["linked_upstream"] == 24
        assert coverage["synthetic_count"] > 0 and coverage["pending_count"] == 0
        assert coverage["sample_status"] == "verified"
        proof = configured.payment(merchant, "PAY-1047")["ledger"]
        assert proof["provenance"] == "synthetic_fixture"
        assert proof["debit_minor"] != proof["credit_minor"]
    assert len(client.records) == 48
    assert configured.payment("north", "PAY-1043")["ledger_ref"] != configured.payment("south", "PAY-1043")["ledger_ref"]


def test_linkage_recovers_after_lost_upstream_response_and_restarted_database(finance):
    tenant = "lost-response"
    finance.seed(tenant, 2, as_of=ANCHOR)
    client = ControlledLedger()
    client.connected = client.lose_response = True
    configured = Finance(finance.db, client)
    first = configured.recover_ledger(tenant, limit=1)
    assert (first["linked"], first["pending_count"], first["recent_status"]) == (0, 1, "upstream_unavailable")
    assert len(client.records) == 1
    restarted = Finance(Database(finance.db.location), client)
    second = restarted.recover_ledger(tenant, limit=1)
    assert (second["linked"], second["pending_count"], second["recent_status"]) == (1, 0, "linked")
    assert len(client.records) == 1
    assert restarted.payment(tenant, "PAY-1043")["ledger"]["provenance"] == "actual_upstream"


def test_linkage_recovers_if_local_transaction_fails_after_successful_post(finance, monkeypatch):
    tenant = "link-failure"
    finance.seed(tenant, 2, as_of=ANCHOR)
    client = ControlledLedger()
    client.connected = True
    configured = Finance(finance.db, client)
    with monkeypatch.context() as patch:
        def crash_before_link(self, row, receipt, actor):
            raise RuntimeError("application exited before committing linkage")

        patch.setattr(LedgerRecovery, "_finish", crash_before_link)
        with pytest.raises(RuntimeError, match="before committing"):
            configured.recover_ledger(tenant, limit=1)
    assert len(client.records) == 1
    assert configured.ledger_coverage(tenant)["pending_count"] == 1
    assert Finance(Database(finance.db.location), client).recover_ledger(tenant, limit=1)["linked"] == 1
    assert len(client.records) == 1


def test_concurrent_linkage_commits_one_application_link_for_replayed_post(finance):
    tenant = "concurrent-link"
    finance.seed(tenant, 2, as_of=ANCHOR)
    client = ControlledLedger()
    client.connected = True
    configured = Finance(finance.db, client)
    with ThreadPoolExecutor(max_workers=4) as workers:
        results = list(workers.map(lambda _: configured.recover_ledger(tenant, limit=1), range(4)))
    assert sum(res["linked"] for res in results) == 1
    assert len(client.records) == 1
    assert sum(row["event"] == "ledger.proof_linked" for row in list_audit(finance.db, tenant)) == 1


def test_missing_local_link_replays_but_missing_upstream_record_fails_closed(finance):
    tenant = "missing-link"
    finance.seed(tenant, 2, as_of=ANCHOR)
    client = ControlledLedger()
    client.connected = True
    configured = Finance(finance.db, client)
    assert configured.recover_ledger(tenant)["linked"] == 1
    reference = configured.payment(tenant, "PAY-1043")["ledger_ref"]
    with finance.db.transaction() as tx:
        tx.execute("UPDATE payments SET ledger_ref=NULL WHERE merchant_id=? AND id='PAY-1043'", (tenant,))
    assert configured.payment(tenant, "PAY-1043")["ledger"]["availability"] == "unlinked"
    assert configured.recover_ledger(tenant)["linked"] == 1
    assert configured.payment(tenant, "PAY-1043")["ledger_ref"] == reference
    assert len(client.records) == 1
    client.records.clear()
    missing = configured.payment(tenant, "PAY-1043")["ledger"]
    assert missing["availability"] == "not_found" and missing["provenance"] == "upstream_unavailable"
    assert {row["kind"] for row in configured.reconcile(tenant, payment_id="PAY-1043")["discrepancies"]} == {
        "delayed_settlement", "missing_ledger",
    }


def test_postgres_recovers_committed_proof_after_http_failure():
    if not (dsn := os.getenv("PAYOPS_TEST_POSTGRES")):
        pytest.skip("PAYOPS_TEST_POSTGRES is required")
    tenant = f"test_{uuid4().hex}"
    db = Database(dsn)
    reopened = Database(dsn)
    client = ControlledLedger()
    client.connected = client.lose_response = True
    try:
        db.initialize()
        Finance(db).seed(tenant, 2, as_of=ANCHOR)
        assert Finance(db, client).recover_ledger(tenant)["pending_count"] == 1
        recovered = Finance(reopened, client)
        assert recovered.recover_ledger(tenant)["linked_upstream"] == 1
        assert recovered.payment(tenant, "PAY-1043")["ledger"]["provenance"] == "actual_upstream"
        assert len(client.records) == 1
    finally:
        reopened.close()
        db.close()


def test_failed_settlement_retry_removes_only_current_discrepancy(finance):
    incident = finance.inject(DEMO, "failed_settlement", seed=16)
    payment_id, settlement_id = incident["payment_id"], incident["settlement_id"]
    before = finance.reconcile(DEMO, payment_id=payment_id)
    assert [row["kind"] for row in before["discrepancies"]] == ["failed_settlement"]
    with finance.db.transaction() as tx, pytest.raises(FinanceError, match="no longer eligible"):
        finance.retry_settlement(tx, DEMO, settlement_id, expected_status="delayed")
    with finance.db.transaction() as tx:
        assert finance.retry_settlement(tx, DEMO, settlement_id, expected_status="failed")["status"] == "settled"
    assert finance.reconcile(DEMO, payment_id=payment_id)["matched"] == 1
    assert finance.run(DEMO, before["id"])["discrepancy_count"] == 1


def test_actor_writes_audit_without_untrusted_webhook_metadata(finance):
    finance.seed(DEMO, 24, actor="admin")
    finance.inject(DEMO, "failed_payment", actor="admin")
    finance.reconcile(DEMO, payment_id="PAY-1043", actor="analyst")
    payment = finance.create_payment(DEMO, amount_minor=20_000, currency="INR", method="UPI",
                                     idempotency_key="webhook-audit", actor="admin")
    now = datetime.now(UTC)
    for _ in range(2):
        finance.process_webhook(DEMO, payment["id"], provider_event_id="AUTH-AUDIT", status="authorized",
                                occurred_at=now, metadata={"unsafe": "private content"}, actor="admin")
    audit = list_audit(finance.db, DEMO)
    assert {entry["event"] for entry in audit} == {
        "simulation.seeded", "simulation.incident_injected", "reconciliation.completed",
        "payment.created", "webhook.recorded", "webhook.repeated",
    }
    assert "private content" not in str(audit)
