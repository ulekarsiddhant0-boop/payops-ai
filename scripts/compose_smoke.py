"""Exercise the built synthetic stack through its genuine public HTTP surface."""

import argparse
import json
from http.cookiejar import CookieJar
from urllib.parse import urlsplit
from urllib.request import HTTPCookieProcessor, Request, build_opener


def verify(url, live_ledger):
    if urlsplit(url).hostname not in {"127.0.0.1", "::1", "localhost"}:
        raise ValueError("Run this smoke test against a disposable loopback workspace.")
    client = build_opener(HTTPCookieProcessor(CookieJar()))

    def call(path, payload=None):
        request = Request(url.rstrip("/") + path, data=json.dumps(payload).encode() if payload is not None else None,
                          headers={"Content-Type": "application/json"} if payload is not None else {})
        with client.open(request, timeout=45) as response:
            raw = response.read(1_000_000)
            if response.headers.get_content_type() == "application/json":
                return json.loads(raw)
            return raw

    ready = call("/ready")
    assert ready["status"] == "ready" and ready["database"] and ready["ledger"]
    assert b"<html" in call("/").lower()
    analyst = call("/api/session", {"role": "analyst", "merchant": "meridian"})
    assert analyst["role"] == "analyst" and analyst["read_only"] is False
    assert call("/api/overview")["payments_count"] >= 20
    system = call("/api/system")
    assert system["database"]["ready"] and system["ledger"]["ready"]
    assert any(run["id"] == "v2-results" for run in system["evaluation_runs"])
    if live_ledger:
        assert ready["ledger_mode"] == "ledger_engine"
        coverage = system["ledger"]["coverage"]
        assert coverage["linked_upstream"] == coverage["target_count"] == coverage["configured_target"]
        assert coverage["pending_count"] == 0 and coverage["synthetic_count"] > 0
        payment = call("/api/payments/PAY-1043")
        assert payment["ledger"]["source"] == "ledger_engine"
        assert payment["ledger"]["debit_minor"] == payment["amount_minor"] == payment["ledger"]["credit_minor"]
        assert call("/api/payments/PAY-1047")["ledger"]["provenance"] == "synthetic_fixture"
    assert call("/api/reconciliation/runs", {"payment_id": "PAY-1043"})["discrepancy_count"] == 1
    report = call("/api/investigations", {"payment_id": "PAY-1043", "question": "Why is this settlement delayed?"})
    assert report["approval_id"] and report["confidence"] == "confirmed"
    assert report["termination_reason"] == "sufficient_evidence" and report["decisions"]
    if live_ledger:
        assert any(
            item["tool"] == "get_ledger_transaction"
            and any(row["source"] == "ledger_engine" for row in item["data"]["rows"])
            for item in report["evidence"]
        )
    call("/api/session", {"role": "approver", "merchant": "meridian"})
    approval = f"/api/approvals/{report['approval_id']}"
    assert call(approval + "/decision", {"decision": "approve"})["status"] == "approved"
    assert call(approval + "/execute", {})["status"] == "executed"
    assert call("/api/reconciliation/runs", {"payment_id": "PAY-1043"})["discrepancy_count"] == 0
    assert any(item["entity_id"] == report["approval_id"] and item["event"] == "approval_executed"
               for item in call("/api/audit"))
    print("Passed ready, frontend, seeded settlement, cited evidence, human approval, audit and clean reconciliation.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--offline", action="store_true", help="Allow fixture ledger evidence when testing the script.")
    args = parser.parse_args()
    verify(args.url, live_ledger=not args.offline)
