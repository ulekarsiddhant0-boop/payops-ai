"""HTTP client for the independently operated, synthetic Go Ledger Engine."""

import hashlib
import json
import re
from http.client import HTTPException
from typing import Any
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


LEDGER_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}\Z")
MAX_RESPONSE = 1024 * 1024


class LedgerUnavailable(RuntimeError):
    """A transport or contract error occurred while fetching ledger evidence."""

    def __init__(self, message: str, code: str = "upstream_unavailable"):
        super().__init__(message)
        self.code = code


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class OfflineLedger:
    mode = "simulated"

    def ready(self) -> bool:
        return True

    def post(self, merchant: str, payment_id: str, amount_minor: int, currency: str) -> None:
        return None

    def read(self, reference: str) -> None:
        return None


class LedgerClient:
    mode = "ledger_engine"

    def __init__(self, url: str, token: str, admin_token: str = "", timeout: float = 2.0):
        parts = urlsplit(url)
        if (
            parts.scheme not in {"https", "http"}
            or not parts.hostname
            or parts.username is not None
            or parts.password is not None
            or parts.path not in {"", "/"}
            or parts.query
            or parts.fragment
        ):
            raise ValueError("LEDGER_URL must be a dedicated Ledger Engine base URL.")
        if not token or token == admin_token:
            raise ValueError("Configure a ledger client token distinct from the optional admin token.")
        self.url = url.rstrip("/")
        self.token = token
        self.admin_token = admin_token
        self.timeout = timeout
        self.opener = build_opener(NoRedirect())

    @property
    def can_post(self) -> bool:
        return bool(self.admin_token)

    def _request(
        self, path: str, *, body: dict | None = None, key: str = "", admin: bool = False,
        absent_ok: bool = False,
    ) -> Any:
        token = self.admin_token if admin else self.token
        if not token:
            raise LedgerUnavailable("Synthetic ledger provisioning is disabled.")
        headers = {"Accept": "application/json", "Authorization": f"Bearer {token}"}
        if body is not None:
            headers.update({"Content-Type": "application/json", "Idempotency-Key": key})
        request = Request(self.url + path, data=json.dumps(body).encode() if body is not None else None,
                          headers=headers)
        try:
            with self.opener.open(request, timeout=self.timeout) as response:
                raw = response.read(MAX_RESPONSE + 1)
                if len(raw) > MAX_RESPONSE:
                    raise LedgerUnavailable("Ledger Engine response exceeded its limit.")
                return json.loads(raw)
        except HTTPError as exc:
            status = exc.code
            exc.close()
            if status == 404 and absent_ok:
                return None
            code = "upstream_unavailable" if status >= 500 or status in {408, 429} else "upstream_rejected"
            raise LedgerUnavailable(f"Ledger Engine returned HTTP {status}.", code) from None
        except (OSError, HTTPException, ValueError) as exc:
            raise LedgerUnavailable("Ledger Engine response was unavailable or invalid.") from exc

    def ready(self) -> bool:
        try:
            return self._request("/ready") == {"status": "ready"}
        except LedgerUnavailable:
            return False

    def post(self, merchant: str, payment_id: str, amount_minor: int, currency: str) -> dict | None:
        if not self.can_post:
            return None
        if type(amount_minor) is not int or not 0 < amount_minor < 2**63:
            raise ValueError("Ledger amount must be a positive signed 64-bit integer.")
        if re.fullmatch(r"[A-Z]{3}", currency) is None:
            raise ValueError("Ledger currency must contain three uppercase letters.")
        # Dedicated synthetic accounts keep each proof retrievable through bounded account history.
        digest = hashlib.sha256(
            json.dumps([merchant, payment_id, amount_minor, currency]).encode()
        ).hexdigest()
        source, destination = f"po.src.{digest}", f"po.dst.{digest}"
        self._request("/accounts", key=f"po.src.{digest}", admin=True, body={
            "id": source, "kind": "system", "currency": currency,
        })
        self._request("/accounts", key=f"po.dst.{digest}", admin=True, body={
            "id": destination, "kind": "merchant", "currency": currency,
        })
        result = self._request("/deposits", key=f"po.deposit.{digest}", admin=True, body={
            "source": source, "destination": destination, "amount": amount_minor,
        })
        try:
            reference = result["transfer"]["id"]
        except (TypeError, KeyError) as exc:
            raise LedgerUnavailable("Ledger Engine deposit omitted the transfer reference.", "invalid_journal") from exc
        observed = self.read(reference)
        if observed is None:
            raise LedgerUnavailable("Ledger Engine deposit did not return readable evidence.")
        if (
            observed["source_account"] != source or observed["destination_account"] != destination
            or observed["currency"] != currency or observed["amount_minor"] != amount_minor
        ):
            raise LedgerUnavailable("Ledger Engine deposit evidence did not match its request.", "inconsistent_journal")
        return observed

    @staticmethod
    def _id(value: str) -> str:
        if not isinstance(value, str) or LEDGER_ID.fullmatch(value) is None:
            raise LedgerUnavailable("Invalid Ledger Engine identifier.")
        return value

    def read(self, reference: str) -> dict | None:
        transfer = self._request(f"/transfers/{self._id(reference)}", absent_ok=True)
        if transfer is None:
            return None
        try:
            currency = transfer["currency"]
            amount = transfer["amount"]
            source = self._id(transfer["source"])
            destination = self._id(transfer["destination"])
            journal = self._id(transfer["ledger_transaction_id"])
            if (
                transfer["id"] != reference or transfer["state"] != "POSTED" or source == destination
                or not isinstance(currency, str) or re.fullmatch(r"[A-Z]{3}", currency) is None
                or type(amount) is not int or amount <= 0
            ):
                raise ValueError("Unexpected ledger transfer state.")
            entries = []
            for account in (source, destination):
                history = self._request(f"/accounts/{account}/transactions?limit=20")
                matches = [row for row in history if row["transaction_id"] == journal]
                if len(matches) != 1 or (
                    matches[0]["account_id"] != account or matches[0]["currency"] != currency
                    or type(matches[0]["amount"]) is not int or matches[0]["amount"] != amount
                ):
                    raise ValueError("Incomplete ledger account history.")
                entries.append(matches[0])
            if {row["side"] for row in entries} != {"debit", "credit"}:
                raise ValueError("Incomplete ledger journal evidence.")
            return {
                "reference": reference,
                "transaction_id": journal,
                "source": self.mode,
                "currency": currency,
                "amount_minor": amount,
                "source_account": source,
                "destination_account": destination,
                "debit_minor": sum(row["amount"] for row in entries if row["side"] == "debit"),
                "credit_minor": sum(row["amount"] for row in entries if row["side"] == "credit"),
                "observed_at": transfer["resolved_at"],
            }
        except (TypeError, KeyError, ValueError) as exc:
            raise LedgerUnavailable("Ledger Engine returned incomplete transfer evidence.", "invalid_journal") from exc
