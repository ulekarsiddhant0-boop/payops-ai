import os
from datetime import date, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

ObjectiveName = Literal[
    "payment_investigation", "payment_reconciliation", "refund_investigation", "webhook_investigation",
    "anomaly", "reconciliation", "merchant_analytics",
]
Metric = Literal["overview", "failure_rate", "payment_methods", "settlement_delays"]
Action = Literal[
    "execute_tool", "request_clarification", "finalize_investigation",
    "abstain_due_to_insufficient_evidence", "propose_resolution",
]
Termination = Literal[
    "sufficient_evidence", "insufficient_evidence", "clarification_required", "step_budget_exhausted",
    "provider_unavailable", "investigation_timeout", "policy_violation", "interrupted",
]
Source = Literal["provider", "simulated", "fallback", "policy"]
Stage = Literal["objective", "decision", "final", "plan", "rank"]


class ProviderContract(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class ParsedObjective(ProviderContract):
    objective: ObjectiveName
    payment_id: str | None
    settlement_id: str | None
    metric: Metric
    compare: bool
    ambiguous: bool


class DecisionArguments(ProviderContract):
    gateway_id: str | None


class ProviderDecision(ProviderContract):
    action: Action
    tool: str | None
    arguments: DecisionArguments
    purpose: str = Field(min_length=1, max_length=160)
    evidence_ids: list[str] = Field(max_length=12)


class FinalSelection(ProviderContract):
    lead_code: str | None
    finding_codes: list[str] = Field(max_length=12)
    evidence_ids: list[str] = Field(max_length=30)


class MetricWindow(BaseModel):
    """A nonempty UTC calendar range with an exclusive end."""

    start: date
    end: date

    @model_validator(mode="after")
    def validate_span(self):
        if not 1 <= (self.end - self.start).days <= 30:
            raise ValueError("A metric window must span 1 to 30 days")
        return self

    def previous(self):
        return MetricWindow(start=self.start - (self.end - self.start), end=self.start)

    @classmethod
    def day(cls, value):
        return cls(start=value, end=value + timedelta(days=1))


class InvestigationLimits(BaseModel):
    max_steps: int = Field(default=12, ge=1, le=15)
    total_timeout: float = Field(default=35.0, gt=0, le=180)
    tool_timeout: float = Field(default=2.0, gt=0, le=30)
    max_provider_calls: int = Field(default=8, ge=0, le=15)
    max_provider_tokens: int = Field(default=12_000, ge=64, le=100_000)
    max_context_bytes: int = Field(default=6_000, ge=512, le=12_000)

    @classmethod
    def from_environment(cls):
        names = {
            "max_steps": "PAYOPS_AGENT_MAX_STEPS", "total_timeout": "PAYOPS_AGENT_TIMEOUT",
            "tool_timeout": "PAYOPS_AGENT_TOOL_TIMEOUT", "max_provider_calls": "PAYOPS_AGENT_PROVIDER_CALLS",
            "max_provider_tokens": "PAYOPS_AGENT_PROVIDER_TOKENS", "max_context_bytes": "PAYOPS_AGENT_CONTEXT_BYTES",
        }
        return cls.model_validate({key: os.environ[name] for key, name in names.items() if name in os.environ})


class DecisionEvent(BaseModel):
    step: int
    action: Action
    tool: str | None = None
    purpose: str
    arguments: dict[str, str] = Field(default_factory=dict)
    evidence_ids: list[str] = Field(default_factory=list)
    source: Source


class Hypothesis(BaseModel):
    code: str
    status: Literal["confirmed", "probable", "contradicted", "insufficient_evidence"]
    supporting_evidence_ids: list[str] = Field(default_factory=list)
    contradicting_evidence_ids: list[str] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)


class ProviderTrace(BaseModel):
    stage: Stage
    provider: str
    status: Literal["ok", "fallback"]
    error: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None


class Execution(BaseModel):
    elapsed_ms: int = 0
    steps: int = 0
    remaining_steps: int = 0
    provider_calls: int = 0
    remaining_provider_calls: int = 0
    input_tokens: int | None = None
    output_tokens: int | None = None
    remaining_provider_tokens: int | None = None
    model: str | None = None
    fallback: bool = False


class FinancialExposure(BaseModel):
    by_currency: dict[str, int]
    evidence_ids: list[str]
