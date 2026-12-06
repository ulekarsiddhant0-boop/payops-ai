import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from http.client import RemoteDisconnected
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.db import Database
from app.finance import Finance
from app.ledger import LedgerClient, LedgerUnavailable
from app.main import create_app


@pytest.fixture
def client(tmp_path):
    settings = Settings(database_url=str(tmp_path / "test.sqlite3"), seed_count=48)
    with TestClient(create_app(settings)) as instance:
        yield instance


def sign_in(client, role="analyst", merchant="meridian"):
    response = client.post("/api/session", json={"role": role, "merchant": merchant})
    assert response.status_code == 200
    assert "HttpOnly" in response.headers["set-cookie"]
    return response.json()


def inspect_delay(client):
    response = client.post("/api/investigations", json={
        "question": "Investigate this delayed settlement.", "payment_id": "PAY-1043",
    })
    assert response.status_code == 201, response.text
    report = response.json()
    assert report["approval_id"]
    return report


@pytest.mark.parametrize("path", [
    "/api/overview", "/api/payments", "/api/payments/PAY-1043", "/api/settlements",
    "/api/reconciliation/runs", "/api/anomalies", "/api/investigations", "/api/approvals",
    "/api/audit", "/api/settings",
])
def test_operations_require_session(client, path):
    response = client.get(path)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "session_required"


def test_readiness_and_correlation(client):
    assert client.get("/health").json() == {"status": "ok"}
    assert client.get("/ready").json()["status"] == "ready"
    response = client.get("/api/overview", headers={"X-Request-ID": "operator-check-55"})
    assert response.json()["error"]["request_id"] == "operator-check-55"
    assert response.headers["X-Request-ID"] == "operator-check-55"
    assert response.headers["Cache-Control"] == "no-store"


@pytest.mark.parametrize("headers", [
    {"Origin": "https://other.example"},
    {"Sec-Fetch-Site": "cross-site"},
    {"Sec-Fetch-Site": "same-site"},
])
def test_session_creation_rejects_cross_origin(client, headers):
    assert client.post("/api/session", headers=headers, json={}).status_code == 403


def test_request_validation_hides_rejected_payload(client):
    response = client.post("/api/session", json={"role": "invalid", "secret": "internal-test-value"})
    assert response.status_code == 422
    assert "internal-test-value" not in response.text
    assert response.json()["error"]["code"] == "invalid_input"


def test_tampered_session_cannot_give_itself_another_role(client):
    sign_in(client)
    token = client.cookies.get("payops_session")
    payload, signature = token.split(".")
    token = payload + "." + ("a" if signature[0] != "a" else "b") + signature[1:]
    client.cookies.clear()
    client.cookies.set("payops_session", token)
    assert client.get("/api/session").status_code == 401


def test_payment_explorer_uses_filters_and_pagination(client):
    sign_in(client)
    page = client.get("/api/payments", params={"limit": 5, "page": 2}).json()
    assert page["total"] == 48
    assert len(page["items"]) == 5
    assert page["offset"] == 5
    results = client.get("/api/payments", params={"status": "failed", "q": "PAY-1042"}).json()
    assert [row["id"] for row in results["items"]] == ["PAY-1042"]


def test_reconciliation_evidence_export_is_tenant_scoped(client):
    sign_in(client)
    run_response = client.post("/api/reconciliation/runs", json={"payment_id": "PAY-1043"})
    assert run_response.status_code == 201
    run = run_response.json()
    assert run["discrepancy_count"] == 1
    route = f"/api/reconciliation/runs/{run['id']}/export"
    exported = client.get(route)
    assert "delayed_settlement" in exported.text
    assert "text/csv" in exported.headers["content-type"]
    sign_in(client, merchant="northstar")
    assert client.get(route).status_code == 404


def verify_settlement_journey(client):
    sign_in(client)
    before = client.post("/api/reconciliation/runs", json={"payment_id": "PAY-1043"}).json()
    assert before["discrepancy_count"] == 1
    report = inspect_delay(client)
    evidence = {row["id"] for row in report["evidence"]}
    assert len(report["tools"]) >= 4
    assert report["confidence"] == "confirmed"
    assert all(set(finding["evidence_ids"]) <= evidence for finding in report["findings"])
    approval = f"/api/approvals/{report['approval_id']}"
    assert client.post(f"{approval}/decision", json={"decision": "approve"}).status_code == 403
    assert client.post(f"{approval}/execute").status_code == 403

    sign_in(client, "approver", "northstar")
    assert client.get(f"/api/investigations/{report['id']}").status_code == 404
    assert client.post(f"{approval}/decision", json={"decision": "approve"}).status_code == 404
    sign_in(client, "approver")
    response = client.post(f"{approval}/decision", json={"decision": "approve"})
    assert response.status_code == 200 and response.json()["status"] == "approved"
    assert client.post(f"{approval}/execute").json()["status"] == "executed"
    after = client.post("/api/reconciliation/runs", json={"payment_id": "PAY-1043"}).json()
    assert after["discrepancy_count"] == 0
    events = client.get("/api/audit").json()
    assert any(row["entity_id"] == report["approval_id"] and "execut" in row["event"] for row in events)
    return report


def test_settlement_investigation_approval_audit_journey(client):
    verify_settlement_journey(client)


def test_live_investigation_sends_typed_events(client):
    sign_in(client)
    with client.stream("POST", "/api/investigations/stream", json={
        "question": "Why did PAY-1042 fail?", "payment_id": "PAY-1042",
    }) as response:
        assert response.status_code == 200
        frames = response.read().decode().split("\n\n")
    assert any(frame.startswith("event: progress") for frame in frames)
    report_frame = next(frame for frame in frames if frame.startswith("event: report"))
    report = json.loads(report_frame.split("\ndata: ")[1])
    assert report["findings"][0]["code"] == "gateway_timeout"


def test_simulation_controls_are_role_restricted(client):
    sign_in(client, "approver")
    assert client.post("/api/simulation/seed", json={"count": 20, "reset": True}).status_code == 403
    sign_in(client, "admin")
    response = client.post("/api/simulation/seed", json={"count": 20, "seed": 7, "reset": True})
    assert response.status_code == 200, response.text
    assert client.get("/api/payments").json()["total"] == 20
    assert any(row["event"] == "simulation.seeded" for row in client.get("/api/audit").json())


def test_create_payment_and_accept_a_replayed_webhook(client):
    sign_in(client, "admin")
    body = {"amount_minor": 9900, "currency": "INR", "method": "UPI"}
    headers = {"Idempotency-Key": "synthetic-test-payment"}
    first = client.post("/api/payments", json=body, headers=headers)
    assert first.status_code == 201, first.text
    replay = client.post("/api/payments", json=body, headers=headers)
    assert replay.status_code == 201 and first.json()["id"] == replay.json()["id"]
    url = f"/api/payments/{first.json()['id']}/webhooks"
    event = {"provider_event_id": "SIM-AUTH-001", "status": "authorized",
             "occurred_at": (datetime.now(UTC) + timedelta(seconds=1)).isoformat()}
    recorded = client.post(url, json=event)
    assert recorded.status_code == 200, recorded.text
    assert client.post(url, json=event).status_code == 200
    payment = client.get(f"/api/payments/{first.json()['id']}").json()
    assert payment["status"] == "authorized"
    assert sum(row["provider_event_id"] == "SIM-AUTH-001" for row in payment["events"]) == 1


def test_ledger_rejects_foreign_identifier_without_a_request():
    ledger = LedgerClient("http://127.0.0.1:1", "synthetic-test-token")
    with pytest.raises(LedgerUnavailable, match="identifier"):
        ledger.read("../health")


@pytest.fixture
def real_ledger():
    url = os.environ.get("PAYOPS_TEST_LEDGER_URL")
    if not url:
        pytest.skip("Set PAYOPS_TEST_LEDGER_URL to run the real Go integration.")
    return LedgerClient(url, os.environ["PAYOPS_TEST_LEDGER_CLIENT_TOKEN"],
                        os.environ["PAYOPS_TEST_LEDGER_ADMIN_TOKEN"])


def test_live_go_ledger_balanced_observations_and_concurrent_replay(real_ledger):
    assert real_ledger.ready()
    with ThreadPoolExecutor(max_workers=5) as workers:
        observed = list(workers.map(lambda _: real_ledger.post("integration", "PAY-CHECK", 12345, "INR"), range(5)))
    assert all(item == observed[0] for item in observed)
    row = observed[0]
    assert row["source"] == "ledger_engine"
    assert row["debit_minor"] == row["credit_minor"] == 12345
    assert real_ledger.read(row["reference"]) == row
    assert real_ledger.read("unknown-integration-test-reference") is None


def test_application_completes_settlement_journey_with_real_ledger_evidence(tmp_path, real_ledger):
    with TestClient(create_app(Settings(database_url=str(tmp_path / "live.sqlite3"), seed_count=60),
                               ledger=real_ledger)) as client:
        sign_in(client)
        coverage = client.get("/api/system").json()["ledger"]["coverage"]
        assert coverage["target_count"] == coverage["linked_upstream"] == 24
        assert coverage["synthetic_count"] > 0 and coverage["pending_count"] == 0
        fixture = client.get("/api/payments/PAY-1047").json()["ledger"]
        assert fixture["provenance"] == "synthetic_fixture" and fixture["debit_minor"] != fixture["credit_minor"]
        payment = client.get("/api/payments/PAY-1043").json()
        evidence = payment["ledger"]
        assert evidence["source"] == "ledger_engine" and evidence["provenance"] == "actual_upstream"
        assert evidence["debit_minor"] == evidence["credit_minor"] == payment["amount_minor"]
        assert evidence["reference"] == payment["ledger_ref"]
        report = verify_settlement_journey(client)
        ledger_observation = next(row for row in report["evidence"] if row["tool"] == "get_ledger_transaction")
        assert ledger_observation["data"]["rows"][0]["transaction_id"] == evidence["transaction_id"]
        assert ledger_observation["data"]["rows"][0]["source"] == "ledger_engine"


def test_application_recovers_lost_committed_go_response(tmp_path, real_ledger, monkeypatch):
    tenant = f"recovery-{uuid4().hex}"
    path = tmp_path / "recovery.sqlite3"
    db = Database(path)
    db.initialize()
    Finance(db).seed(tenant, 2)
    open_request = real_ledger.opener.open
    committed = []

    def lose_first_deposit_response(request, *args, **kwargs):
        response = open_request(request, *args, **kwargs)
        if request.selector == "/deposits" and not committed:
            with response:
                committed.append(json.load(response)["transfer"]["id"])
            raise RemoteDisconnected("Lost the committed deposit response")
        return response

    monkeypatch.setattr(real_ledger.opener, "open", lose_first_deposit_response)
    first = Finance(db, real_ledger).recover_ledger(tenant, limit=1)
    assert (first["linked"], first["pending_count"], first["recent_status"]) == (0, 1, "upstream_unavailable")
    upstream = real_ledger.read(committed[0])
    assert upstream is not None
    db.close()

    restarted = Finance(Database(path), real_ledger)
    with ThreadPoolExecutor(max_workers=2) as workers:
        results = list(workers.map(lambda _: restarted.recover_ledger(tenant, limit=1), range(2)))
    assert sum(result["linked"] for result in results) == 1
    assert restarted.ledger_coverage(tenant)["pending_count"] == 0
    evidence = restarted.payment(tenant, "PAY-1043")["ledger"]
    assert evidence["reference"] == committed[0] and evidence["transaction_id"] == upstream["transaction_id"]
