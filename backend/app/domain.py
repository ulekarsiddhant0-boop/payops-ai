"""Payment lifecycle rules and portable financial value helpers."""
from __future__ import annotations

from datetime import UTC, datetime

PAYMENT_TRANSITIONS = {
    "created": {"authorized", "failed"},
    "authorized": {"captured", "failed"},
    "captured": {"partially_refunded", "refunded"},
    "partially_refunded": {"partially_refunded", "refunded"},
    "failed": set(),
    "refunded": set(),
}
SETTLEMENT_TRANSITIONS = {
    "pending": {"processing", "delayed", "failed"},
    "processing": {"settled", "delayed", "failed"},
    "delayed": {"processing", "failed"},
    "failed": {"processing"},
    "settled": set(),
}
CAPTURED_STATES = {"captured", "partially_refunded", "refunded"}
METHODS = ("UPI", "Card", "Net banking", "Wallet")
GATEWAYS = ("Razor Mock", "Swift Mock")


class FinanceError(ValueError):
    def __init__(self, code: str, message: str, status_code: int = 422):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def utc_now() -> datetime:
    return datetime.now(UTC)


def iso(value: datetime) -> str:
    if value.tzinfo is None:
        raise ValueError("A timezone-aware timestamp is required")
    return value.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def transition(states: dict[str, set[str]], current: str, target: str) -> None:
    if target not in states.get(current, set()):
        raise FinanceError("invalid_transition", f"Cannot transition from {current} to {target}")


def found(row):
    return dict(row) if row is not None else None

