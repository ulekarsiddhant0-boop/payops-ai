import json

import pytest
from fastapi.testclient import TestClient

from app import demo
from app.auth import COOKIE
from app.config import Settings
from app.db import Database
from app.finance import Finance
from app.main import create_app


ORIGIN = "https://review.example"
KEY = "synthetic-session-key-for-interactive-demo-tests"


def demo_settings(tmp_path, **overrides):
    defaults = {
        "database_url": str(tmp_path / "demo.sqlite3"),
        "access_mode": "hosted_interactive",
        "session_key": KEY,
        "secure_cookie": True,
        "public_origin": ORIGIN,
        "seed_count": 12,
    }
    return Settings(**(defaults | overrides))


def browser(app):
    return TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN})


@pytest.fixture
def reviewers(tmp_path):
    with browser(create_app(demo_settings(tmp_path))) as first:
        second = browser(first.app)
        try:
            yield first, second
        finally:
            second.close()


def sign_in(client, role="analyst"):
    response = client.post("/api/session", json={"role": role, "merchant": "meridian"})
    assert response.status_code == 200, response.text
    session = response.json()
    assert session["role"] == role
    assert session["access_mode"] == "hosted_interactive"
    assert session["read_only"] is False
    return response


def reconcile_delay(client):
    response = client.post("/api/reconciliation/runs", json={"payment_id": "PAY-1043"})
    assert response.status_code == 201, response.text
    return response.json()


def investigate_delay(client):
    with client.stream("POST", "/api/investigations/stream", json={
        "question": "Why is this settlement delayed?", "payment_id": "PAY-1043",
    }) as response:
        assert response.status_code == 200
        frames = response.read().decode().split("\n\n")
    assert any(frame.startswith("event: progress\n") for frame in frames)
    report = next(frame for frame in frames if frame.startswith("event: report\n"))
    return json.loads(report.split("\ndata: ", maxsplit=1)[1])


def test_interactive_demo_serves_frontend_and_health_without_initial_login(tmp_path):
    dist = tmp_path / "dist"
    assets = dist / "assets"
    assets.mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><title>PayOps AI test</title>", encoding="utf-8")
    (assets / "main.js").write_text("/* test frontend asset */", encoding="utf-8")

    with browser(create_app(demo_settings(tmp_path, frontend_dist=dist))) as client:
        assert client.get("/health").json() == {"status": "ok"}
        ready = client.get("/ready")
        assert ready.status_code == 200
        assert ready.json() == {"status": "ready", "database": True, "ledger": True, "ledger_mode": "simulated"}
        for path in ("/", "/reconciliation", "/investigations", "/settings"):
            response = client.get(path)
            assert response.status_code == 200
            assert "PayOps AI test" in response.text
            assert response.headers["strict-transport-security"] == "max-age=31536000"
        assert client.get("/assets/main.js").text == "/* test frontend asset */"
        assert client.get("/assets/missing.js").status_code == 404
        for path in ("/api/docs", "/api/openapi.json"):
            assert client.get(path).status_code == 404
        assert client.get("/api/session").status_code == 401
        assert client.get("/api/overview").status_code == 401
        assert client.get("/api/access").json() == {"access_mode": "hosted_interactive"}


def test_interactive_demo_only_grants_restricted_same_origin_sessions(reviewers):
    client, _ = reviewers
    assert client.post("/api/session/reset").status_code == 401
    assert client.post("/api/session", json={}, headers={"Origin": ""}).status_code == 403
    assert client.post("/api/session", json={}, headers={"Origin": "https://other.example"}).status_code == 403
    assert client.post("/api/session", json={"role": "admin"}).status_code == 403
    assert client.post("/api/session", json={"merchant": "northstar"}).status_code == 403
    assert client.post("/api/session", json={"role": "approver"}).status_code in {401, 403}

    session = sign_in(client)
    cookie_directives = {item.strip().lower() for item in session.headers["set-cookie"].split(";")[1:]}
    assert {"secure", "httponly", "samesite=strict", "path=/api"} <= cookie_directives
    assert any(item.startswith("max-age=") and int(item.partition("=")[2]) > 0 for item in cookie_directives)
    assert client.get("/api/payments/PAY-1043").json()["ledger"]["provenance"] == "synthetic_fixture"
    settings = client.get("/api/settings").json()
    assert settings["environment"] == "synthetic"
    assert settings["provider"] == settings["ledger_mode"] == "simulated"
    assert list(settings["merchants"]) == ["meridian"]
    assert client.get("/api/system").json()["database"] == {"ready": True}

    sign_in(client, "approver")
    assert client.get("/api/session").json()["workspace_id"] == session.json()["workspace_id"]
    assert client.post("/api/session", json={"role": "admin"}).status_code == 403
    assert client.post("/api/session", json={"merchant": "northstar"}).status_code == 403
    for route, payload in (
        ("/api/ledger/recover", {}),
        ("/api/simulation/seed", {"count": 48, "reset": True}),
        ("/api/simulation/incidents", {"scenario": "delayed_settlement"}),
    ):
        assert client.post(route, json=payload).status_code == 403
    assert client.post("/api/payments", json={"amount_minor": 100, "currency": "INR", "method": "UPI"},
                       headers={"Idempotency-Key": "demo-test-payment"}).status_code == 403


def test_interactive_demo_keeps_settlement_corrections_and_audit_isolated(reviewers):
    first, second = reviewers
    sign_in(first)
    sign_in(second)
    assert first.cookies.get(COOKIE) != second.cookies.get(COOKIE)
    before = reconcile_delay(first)
    assert before["discrepancy_count"] == 1
    assert before["discrepancies"][0]["kind"] == "delayed_settlement"
    report = investigate_delay(first)
    assert report["provider"] == "simulated"
    assert report["decisions"] and report["hypotheses"] and report["evidence"]
    assert report["approval_id"]

    approval = f"/api/approvals/{report['approval_id']}"
    run = f"/api/reconciliation/runs/{before['id']}"
    assert first.post(f"{approval}/decision", json={"decision": "approve"}).status_code == 403
    assert first.post(f"{approval}/execute").status_code == 403
    sign_in(second, "approver")
    for path in (f"/api/investigations/{report['id']}", approval, run, f"{run}/export"):
        assert second.get(path).status_code == 404
    assert second.post(f"{approval}/decision", json={"decision": "approve"}).status_code == 404
    assert second.post(f"{approval}/execute").status_code == 404

    sign_in(first, "approver")
    proposal = first.get(approval).json()
    assert proposal["status"] == "pending" and proposal["action"] == "retry_settlement"
    assert first.post(f"{approval}/decision", json={"decision": "approve"}).json()["status"] == "approved"
    assert first.post(f"{approval}/execute").json()["status"] == "executed"
    assert reconcile_delay(first)["discrepancy_count"] == 0
    assert reconcile_delay(second)["discrepancy_count"] == 1
    first_events = first.get("/api/audit").json()
    assert any(row["event"] == "approval_executed" and row["entity_id"] == report["approval_id"]
               for row in first_events)
    assert all(row["entity_id"] != report["approval_id"] for row in second.get("/api/audit").json())


def test_interactive_demo_reset_removes_old_session_and_keeps_other_visitors(reviewers):
    first, second = reviewers
    sign_in(first)
    sign_in(first, "approver")
    sign_in(second)
    first_run = reconcile_delay(first)
    second_run = reconcile_delay(second)
    old_cookie = first.cookies.get(COOKIE)

    reset = first.post("/api/session/reset")
    assert reset.status_code == 200, reset.text
    assert reset.json()["role"] == "analyst"
    assert first.cookies.get(COOKIE) != old_cookie
    assert first.get(f"/api/reconciliation/runs/{first_run['id']}").status_code == 404
    assert second.get(f"/api/reconciliation/runs/{second_run['id']}").status_code == 200
    assert reconcile_delay(first)["discrepancy_count"] == 1

    first.cookies.clear()
    first.cookies.set(COOKIE, old_cookie)
    assert first.get("/api/session").status_code == 401


def test_interactive_demo_reinitializes_a_fresh_workspace_after_restart(tmp_path):
    settings = demo_settings(tmp_path)
    with browser(create_app(settings)) as original:
        sign_in(original)
        previous_run = reconcile_delay(original)
        old_cookie = original.cookies.get(COOKIE)

    with browser(create_app(settings)) as restarted:
        assert restarted.get("/ready").status_code == 200
        restarted.cookies.set(COOKIE, old_cookie)
        assert restarted.get("/api/session").status_code == 401
        restarted.cookies.clear()
        sign_in(restarted)
        assert restarted.get(f"/api/reconciliation/runs/{previous_run['id']}").status_code == 404
        assert restarted.get("/api/investigations").json() == []
        assert reconcile_delay(restarted)["discrepancy_count"] == 1


def test_interactive_demo_expires_sessions_and_reclaims_capacity(tmp_path, monkeypatch):
    clock = [0]
    monkeypatch.setattr(demo, "monotonic", lambda: clock[0])
    monkeypatch.setattr(demo, "DEMO_CAPACITY", 1)
    with browser(create_app(demo_settings(tmp_path))) as first:
        second = browser(first.app)
        try:
            original = sign_in(first).json()["workspace_id"]
            assert second.post("/api/session", json={}).status_code == 503
            clock[0] += demo.DEMO_SECONDS + 1
            assert first.get("/api/session").status_code == 401
            assert original != sign_in(second).json()["workspace_id"]
        finally:
            second.close()


def test_interactive_demo_bounds_persistent_work_per_workspace(reviewers, monkeypatch):
    first, second = reviewers
    monkeypatch.setitem(demo.DEMO_OPERATIONS, "reconciliations", 1)
    sign_in(first)
    sign_in(second)
    reconcile_delay(first)
    limited = first.post("/api/reconciliation/runs", json={"payment_id": "PAY-1043"})
    assert limited.status_code == 429
    assert limited.json()["error"]["code"] == "demo_operation_limit"
    assert reconcile_delay(second)["discrepancy_count"] == 1
    first.post("/api/session/reset").raise_for_status()
    assert reconcile_delay(first)["discrepancy_count"] == 1


def test_interactive_demo_never_uses_existing_data_or_remote_provider(tmp_path, monkeypatch):
    settings = demo_settings(tmp_path, demo_login=False, auto_seed=False)
    existing = Database(settings.database_url)
    existing.initialize()
    try:
        Finance(existing).seed("meridian", count=40)
        monkeypatch.setenv("PAYOPS_AI_PROVIDER", "openai")
        with browser(create_app(settings)) as client:
            sign_in(client)
            assert client.get("/api/payments").json()["total"] == settings.seed_count
            assert investigate_delay(client)["provider"] == "simulated"
        assert Finance(existing).payments("meridian")["total"] == 40
    finally:
        existing.close()


@pytest.mark.parametrize("overrides", ({"database_url": "postgresql://server/payops"}, {"ledger_url": ORIGIN}))
def test_interactive_demo_rejects_remote_backends(tmp_path, overrides):
    with pytest.raises(ValueError, match="requires SQLite"):
        demo_settings(tmp_path, **overrides)
