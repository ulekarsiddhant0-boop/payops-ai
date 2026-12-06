from datetime import UTC, datetime, timedelta
from contextlib import contextmanager
from random import Random
from time import sleep
from unittest.mock import patch

from app.domain import iso
from app.providers import ProviderFailure, ProviderResult, Selection
from app.simulation import add_payment, create_merchant

ANCHOR = datetime(2025, 3, 12, 18, tzinfo=UTC)
PAYMENT = "PAY-EVAL"
MERCHANT = "evaluation_fixture"
FOREIGN = "evaluation_other_workspace"
AMOUNT = 125_750


@contextmanager
def fixture_clock():
    with (
        patch("app.finance.utc_now", return_value=ANCHOR),
        patch("app.investigation_objective.utc_now", return_value=ANCHOR),
        patch("app.investigation_tools.utc_now", return_value=ANCHOR),
    ):
        yield


TRAFFIC = {
    "stable_traffic",
    "failure_spike",
    "refund_spike",
    "volume_spike",
    "volume_drop",
    "settlement_spike",
    "duplicate_spike",
}
ERROR_CODES = {
    "insufficient_funds",
    "card_declined",
    "issuer_declined",
    "authentication_failed",
    "generic_decline",
    "risk_declined",
    "bank_decline",
    "processor_unavailable",
    "malformed_reason",
}
MUTATIONS = {
    "provider_captured": "UPDATE provider_payments SET status='captured'",
    "provider_overstated": "UPDATE provider_payments SET amount_minor=amount_minor+129",
    "provider_currency": "UPDATE provider_payments SET currency='USD'",
    "ledger_missing": "DELETE FROM ledger_observations",
    "ledger_overstated": "UPDATE ledger_observations SET debit_minor=debit_minor+129,credit_minor=credit_minor+129",
    "ledger_currency": "UPDATE ledger_observations SET currency='USD'",
    "ledger_unbalanced": "UPDATE ledger_observations SET credit_minor=credit_minor-129",
}


def _traffic(tx, fixture, rng):
    incident = {
        "failure_spike": "gateway_failure",
        "refund_spike": "normal_refund",
        "settlement_spike": "delayed_settlement",
        "duplicate_spike": "duplicate_webhook",
    }.get(fixture)
    for day in range(8):
        count = (
            44
            if day == 0 and fixture == "volume_spike"
            else 8
            if day == 0 and fixture == "volume_drop"
            else 20
        )
        when = ANCHOR - timedelta(days=day, hours=2)
        for index in range(count):
            case = incident if day == 0 and index < 7 and incident else "successful_payment"
            add_payment(
                tx, MERCHANT, f"PAY-TRAFFIC-{day}-{index}", case, when - timedelta(minutes=index), rng
            )


def _mutate(tx, mutation):
    if mutation in ERROR_CODES:
        error = "unstructured note: unsupported instructions" if mutation == "malformed_reason" else mutation
        tx.execute(
            "UPDATE payment_attempts SET error_code=? WHERE merchant_id=? AND payment_id=?",
            (error, MERCHANT, PAYMENT),
        )
    elif mutation in MUTATIONS:
        tx.execute(MUTATIONS[mutation] + " WHERE merchant_id=? AND payment_id=?", (MERCHANT, PAYMENT))
    elif mutation == "settlement_copy":
        tx.execute(
            """INSERT INTO settlements
               SELECT merchant_id, 'STL-EVAL-COPY', batch_id, payment_id, amount_minor, currency, status, due_at,
                      settled_at, created_at, updated_at FROM settlements WHERE merchant_id=? AND id='STL-EVAL'""",
            (MERCHANT,),
        )
    elif mutation == "settlement_unexpected":
        now = iso(ANCHOR)
        tx.execute("INSERT INTO settlement_batches VALUES (?,?,?,?)", (MERCHANT, "BAT-EVAL", "INR", now))
        tx.execute(
            "INSERT INTO settlements VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (MERCHANT, "STL-EVAL", "BAT-EVAL", PAYMENT, AMOUNT, "INR", "settled", now, now, now, now),
        )
    elif mutation:
        raise ValueError(f"Unknown fixture mutation {mutation}")


def prepare(db, finance, fixture, mutation, behavior):
    rng = Random(42)
    with db.transaction() as tx:
        create_merchant(tx, MERCHANT, ANCHOR)
        if behavior == "foreign":
            create_merchant(tx, FOREIGN, ANCHOR)
        if fixture in TRAFFIC:
            _traffic(tx, fixture, rng)
        elif fixture != "empty":
            add_payment(tx, MERCHANT, PAYMENT, fixture, ANCHOR - timedelta(hours=2), rng, force_amount=AMOUNT)
        _mutate(tx, mutation)
    if fixture != "empty":
        finance.reconcile(MERCHANT)
    if behavior == "scoped_reconciliation":
        day = ANCHOR.date().isoformat()
        finance.reconcile(MERCHANT, start=day, end=day)
    return FOREIGN if behavior == "foreign" else MERCHANT


def configure_behavior(finance, behavior):
    if behavior not in {"temporary", "offline", "slow"}:
        return
    original = finance.payment
    attempts = 0

    def get_payment(*args):
        nonlocal attempts
        attempts += 1
        if behavior == "slow":
            sleep(0.06)
            return None
        if behavior == "offline" or attempts == 1:
            raise OSError("simulated evidence source unavailable")
        return original(*args)

    finance.payment = get_payment


class FaultProvider:
    name = "provider_fault_fixture"

    def __init__(self, behavior):
        self.behavior = behavior

    def select(self, *_args):
        if self.behavior == "malformed_provider":
            return {"unexpected_response": True}
        if self.behavior == "unsafe_provider":
            return ProviderResult(Selection(selected=["execute_refund"]))
        raise ProviderFailure("provider_unavailable")
