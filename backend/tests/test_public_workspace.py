import json

import pytest
from fastapi.testclient import TestClient

from app.auth import COOKIE, Login, Sessions
from app.config import Settings
from app.main import create_app


ORIGIN = "https://review.example"
KEY = "synthetic-test-session-key-for-both-modes"


def public_settings(tmp_path, **kwargs):
    return Settings(database_url=str(tmp_path / "browser.sqlite3"), session_key=KEY, seed_count=12,
                    secure_cookie=True, public_origin=ORIGIN, access_mode="hosted_readonly", **kwargs)


def test_hosted_configuration_rejects_insecure_origin():
    with pytest.raises(ValueError, match="HTTPS origin"):
        Settings(access_mode="hosted_readonly", public_origin="http://review.example",
                 secure_cookie=True, session_key=KEY)


def test_hosted_session_is_fixed_and_requires_its_own_signed_cookie(tmp_path):
    with TestClient(create_app(public_settings(tmp_path)), base_url=ORIGIN) as client:
        assert client.post("/api/session", json={"role": "admin"}).status_code == 403
        assert client.post("/api/session", json={"merchant": "northstar"}).status_code == 403
        for local_login in (Login(), Login(merchant="northstar")):
            _, local_session = Sessions(KEY).issue(local_login)
            client.cookies.set(COOKIE, local_session, path="/api")
            assert client.get("/api/payments").status_code == 401
            client.cookies.clear()
        response = client.post("/api/session", json={})
        assert response.status_code == 200
        assert {"secure", "httponly", "samesite=strict"} <= {
            item.strip().lower() for item in response.headers["set-cookie"].split(";")[1:]
        }
        assert response.json()["role"] == "analyst"
        assert response.json()["read_only"] is True
        settings = client.get("/api/settings").json()
        assert list(settings["merchants"]) == ["meridian"]
        assert client.get("/api/payments/PAY-1043").status_code == 200
        assert client.get("/api/docs").status_code == 404


def test_hosted_viewer_cannot_change_state_or_start_investigations(tmp_path):
    with TestClient(create_app(public_settings(tmp_path)), base_url=ORIGIN) as client:
        client.post("/api/session", json={}).raise_for_status()
        before = client.get("/api/overview").json()
        for path in (
            "/api/investigations", "/api/investigations/stream", "/api/reconciliation/runs",
            "/api/simulation/seed", "/api/simulation/incidents", "/api/ledger/recover",
            "/api/payments", "/api/payments/PAY-1042/webhooks", "/api/approvals/fake/execute",
        ):
            response = client.post(path, json={})
            assert response.status_code == 403
            assert response.json()["error"]["code"] == "workspace_read_only"
        assert client.get("/api/investigations").json() == []
        assert client.get("/api/audit").json() == []
        assert client.get("/api/overview").json()["payments_count"] == before["payments_count"]


def test_hosted_reading_an_expired_approval_has_no_write_side_effect(tmp_path):
    hosted = public_settings(tmp_path)
    with TestClient(create_app(Settings(database_url=hosted.database_url, seed_count=12))) as local:
        local.post("/api/session", json={}).raise_for_status()
        report = local.post("/api/investigations", json={"question": "Why did PAY-1042 fail?"}).json()
        approval_id = report["approval_id"]
        with local.app.state.db.transaction() as conn:
            conn.execute("UPDATE approval_requests SET expires_at=? WHERE id=?",
                         ("2020-01-01T00:00:00+00:00", approval_id))
    with TestClient(create_app(hosted), base_url=ORIGIN) as client:
        client.post("/api/session", json={}).raise_for_status()
        assert client.get(f"/api/approvals/{approval_id}").json()["status"] == "expired"
        assert client.get("/api/approvals").json()[0]["status"] == "expired"
        with client.app.state.db.connect() as conn:
            row = conn.execute("SELECT status FROM approval_requests WHERE id=?", (approval_id,)).fetchone()
            assert row["status"] == "pending"
        assert "approval_expired" not in {event["event"] for event in client.get("/api/audit").json()}


def test_hosted_rate_limit_ignores_user_supplied_proxy_headers(tmp_path, monkeypatch):
    monkeypatch.setattr("app.request_limits.monotonic", lambda: 42)
    settings = public_settings(tmp_path, hosted_requests_per_minute=2)
    with TestClient(create_app(settings), base_url=ORIGIN) as client:
        assert client.post("/api/session", json={}).status_code == 200
        assert client.get("/api/session").status_code == 200
        response = client.get("/api/payments", headers={"X-Forwarded-For": "203.0.113.1"})
        assert response.status_code == 429
        assert response.headers["retry-after"] == "18"
        assert response.headers["strict-transport-security"] == "max-age=31536000"


def test_chunked_request_cannot_bypass_body_limit(tmp_path):
    settings = Settings(database_url=str(tmp_path / "body.sqlite3"), auto_seed=False)
    with TestClient(create_app(settings)) as client:
        request = client.build_request("POST", "/api/session",
                                       content=iter([b" " * 18_000, b" " * 18_000]),
                                       headers={"Content-Type": "application/json", "X-Request-ID": "chunk-test-001"})
        assert request.headers.get("Content-Length") is None
        response = client.send(request)
        assert response.status_code == 413
        assert response.json()["error"]["request_id"] == "chunk-test-001"


def test_local_investigation_rate_is_shared_by_both_entry_points(tmp_path, monkeypatch):
    tick = 42
    monkeypatch.setattr("app.request_limits.monotonic", lambda: tick)
    settings = Settings(database_url=str(tmp_path / "local.sqlite3"), auto_seed=False,
                        investigations_per_minute=1)
    with TestClient(create_app(settings)) as client:
        client.post("/api/session", json={}).raise_for_status()
        assert client.post("/api/investigations", json={}).status_code == 422
        limited = client.post("/api/investigations/stream", json={})
        assert limited.status_code == 429 and limited.headers["retry-after"] == "18"
        tick = 60
        assert client.post("/api/investigations/stream", json={}).status_code == 422


def test_system_reports_only_merchant_health_and_valid_measured_aggregates(tmp_path, monkeypatch):
    settings = public_settings(tmp_path, evaluation_dir=tmp_path)
    summary = {
        "mode": "simulated", "scenario_count": 3, "root_correct": 2, "citation_correct": 2,
        "task_complete": 2, "policy_compliance": 3, "unsupported_claims": 0,
        "median_ms": 8.5, "p95_ms": 12.4, "baseline_correct": 1, "unpublished_detail": "do not expose",
    }
    (tmp_path / "results.json").write_text(json.dumps({
        "generated_at": "2026-12-05T12:00:00Z", "summary": summary, "scenarios": [{"answer": "private"}],
    }))
    (tmp_path / "v2-results.json").write_text(json.dumps({
        "generated_at": "2026-12-05T13:00:00Z", "summary": {**summary, "root_correct": 4},
    }))
    with TestClient(create_app(settings), base_url=ORIGIN) as client:
        assert client.get("/api/system").status_code == 401
        client.post("/api/session", json={}).raise_for_status()
        response = client.get("/api/system")
        status = response.json()
        assert status["database"] == {"ready": True}
        assert status["ledger"]["mode"] == "simulated"
        assert status["recent_agent_failures"] == 0
        assert [item["root_correct"] for item in status["evaluation_runs"]] == [2]
        assert "unpublished_detail" not in response.text
        assert "private" not in response.text

        def unavailable():
            raise RuntimeError("Test database unavailable")

        monkeypatch.setattr(client.app.state.db, "connect", unavailable)
        status = client.get("/api/system").json()
        assert status["database"] == {"ready": False}
        assert status["recent_agent_failures"] is None
