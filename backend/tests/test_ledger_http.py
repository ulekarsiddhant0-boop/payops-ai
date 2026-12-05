import json
from urllib.error import HTTPError, URLError
from unittest.mock import Mock

import pytest

from app.ledger import LedgerClient, LedgerUnavailable


@pytest.fixture
def client():
    return LedgerClient("http://ledger.test:8080", "synthetic-client", "synthetic-admin")


def reply(payload):
    response = Mock()
    response.read.return_value = json.dumps(payload).encode()
    manager = Mock()
    manager.__enter__ = Mock(return_value=response)
    manager.__exit__ = Mock(return_value=False)
    return manager


@pytest.mark.parametrize("url", [
    "file:///tmp/ledger", "http://user:password@ledger", "http://ledger/accounts", "https://ledger/?token=secret",
])
def test_ledger_requires_a_clean_http_base_url(url):
    with pytest.raises(ValueError, match="base URL"):
        LedgerClient(url, "synthetic-client")


def test_ledger_posts_idempotently_and_reads_actual_journal_entries(client):
    transfer = {
        "id": "transfer-1", "state": "POSTED", "currency": "INR", "ledger_transaction_id": "journal-1",
        "source": "source-1", "destination": "destination-1", "resolved_at": "2026-12-05T00:00:00Z",
    }
    unrelated = {"transaction_id": "unrelated", "side": "debit", "amount": 5000, "currency": "INR"}
    debit = {**unrelated, "transaction_id": "journal-1", "amount": 1250}
    credit = {**debit, "side": "credit"}
    calls = [reply({}), reply({}), reply({"transfer": transfer}), reply(transfer),
             reply([debit, unrelated]), reply([credit]), reply({}), reply({}), reply({"transfer": transfer}),
             reply(transfer), reply([debit, unrelated]), reply([credit])]
    client.opener.open = Mock(side_effect=calls)
    row = client.post("meridian", "PAY-1043", 1250, "INR")
    assert row == client.post("meridian", "PAY-1043", 1250, "INR")
    assert row["reference"] == "transfer-1" and row["transaction_id"] == "journal-1"
    assert row["credit_minor"] == row["debit_minor"] == 1250
    requests = [call.args[0] for call in client.opener.open.call_args_list]
    assert [request.selector for request in requests[:6]] == [
        "/accounts", "/accounts", "/deposits", "/transfers/transfer-1",
        "/accounts/source-1/transactions?limit=20", "/accounts/destination-1/transactions?limit=20",
    ]
    assert requests[0].headers["Authorization"] == "Bearer synthetic-admin"
    assert requests[3].headers["Authorization"] == "Bearer synthetic-client"
    assert requests[2].headers["Idempotency-key"] == requests[8].headers["Idempotency-key"]
    assert json.loads(requests[2].data)["amount"] == 1250


def test_ledger_treats_http_not_found_differently_from_unavailability(client):
    client.opener.open = Mock(side_effect=[
        HTTPError("http://ledger.test", 404, "", {}, None), URLError("transport failed"),
    ])
    assert client.read("transfer-1") is None
    with pytest.raises(LedgerUnavailable, match="unavailable"):
        client.read("transfer-1")


def test_read_only_client_avoids_demo_provisioning():
    client = LedgerClient("http://ledger.test:8080", "synthetic-client")
    client.opener.open = Mock()
    assert client.post("meridian", "PAY-1043", 1250, "INR") is None
    client.opener.open.assert_not_called()
