import json
from concurrent.futures import TimeoutError
from time import perf_counter, sleep

from .investigation_contracts import ProviderTrace
from .investigation_tools import bounded_call
from .providers import ProviderFailure, ProviderResult, Selection, StructuredResult

TRANSIENT = {"provider_rate_limited", "provider_unavailable", "provider_timeout"}
POLICY = {
    "duplicate_tool_call", "provider_unknown_evidence", "provider_disallowed_action",
    "provider_disallowed_selection", "provider_invalid_tool_arguments", "provider_unexpected_tool",
    "provider_disallowed_objective", "provider_unverified_report",
}


class ProviderControl:
    def __init__(self, provider, state, limits, deadline):
        self.provider = provider
        self.state = state
        self.limits = limits
        self.deadline = deadline
        self.modern = callable(getattr(provider, "complete", None))
        self.disabled = False
        self.network_unavailable = False

    def structured(self, stage, context, schema, validate):
        def ask(output_limit):
            response = self.provider.complete(stage, context, schema, max_output_tokens=output_limit)
            if not isinstance(response, StructuredResult) or not isinstance(response.value, schema):
                raise ProviderFailure("provider_invalid_output")
            return response

        schema_bytes = len(json.dumps(schema.model_json_schema(), ensure_ascii=True))
        return self._run(stage, context, ask, validate, schema_bytes=schema_bytes)

    def legacy(self, stage, choices, context):
        def ask(_):
            response = self.provider.select(stage, self.state.objective.name, choices, context)
            if not isinstance(response, ProviderResult) or not isinstance(response.selection, Selection):
                raise ProviderFailure("provider_invalid_output")
            return StructuredResult(response.selection, response.input_tokens, response.output_tokens)

        def validate(value):
            if len(set(value.selected)) != len(value.selected) or not set(value.selected).issubset(choices):
                raise ValueError("provider_disallowed_selection")
            return value.selected

        return self._run(stage, {"choices": choices, "context": context}, ask, validate)

    def _run(self, stage, context, invoke, validate, *, schema_bytes=0):
        if self.disabled or self.provider.name == "simulated":
            return None
        encoded = len(json.dumps(context, ensure_ascii=True, separators=(",", ":")).encode())
        if encoded > self.limits.max_context_bytes:
            self._trace(stage, "provider_context_budget_exceeded")
            return None
        use = self.state.execution
        estimated_input = (encoded + schema_bytes + 3) // 4 + 256
        for attempt in range(2):
            remaining = self.deadline - perf_counter()
            tokens = use.remaining_provider_tokens
            output = min(400, tokens - estimated_input) if tokens is not None else 400
            no_budget = use.remaining_provider_calls <= 0 or output < 128
            if no_budget or remaining <= 0:
                self._trace(stage, "provider_budget_exhausted" if no_budget else "provider_timeout")
                self.disabled = True
                break
            use.provider_calls += 1
            use.remaining_provider_calls -= 1
            usage = None
            try:
                usage = bounded_call(lambda: invoke(output), min(remaining, 9.0))
                result = validate(usage.value)
                self._trace(stage, usage=usage, estimated_input=estimated_input, output_limit=output)
                return result
            except (ProviderFailure, TimeoutError, ValueError) as exc:
                if isinstance(exc, ProviderFailure):
                    code, delay = exc.code, exc.retry_after or 0
                    usage = usage or exc
                elif isinstance(exc, TimeoutError):
                    code, delay = "provider_timeout", 0
                else:
                    code, delay = (str(exc) if str(exc) in POLICY else "provider_invalid_output"), 0
                self._trace(stage, code, usage, estimated_input=estimated_input, output_limit=output)
                if (
                    self.modern and code in TRANSIENT and attempt == 0
                    and delay <= 0.25 and self.deadline - perf_counter() > delay + 0.10
                    and use.remaining_provider_calls > 0
                ):
                    if delay:
                        sleep(delay)
                    continue
                if self.modern and code in TRANSIENT | {"provider_authentication_failed", "provider_not_configured"}:
                    self.disabled = self.network_unavailable = True
                break
        return None

    def _trace(self, stage, error=None, usage=None, *, estimated_input=0, output_limit=0):
        state = self.state
        input_tokens = getattr(usage, "input_tokens", None)
        output_tokens = getattr(usage, "output_tokens", None)
        execution = state.execution
        if input_tokens is not None:
            execution.input_tokens = (execution.input_tokens or 0) + input_tokens
        if output_tokens is not None:
            execution.output_tokens = (execution.output_tokens or 0) + output_tokens
        if execution.remaining_provider_tokens is not None:
            consumed = (estimated_input if input_tokens is None else input_tokens) + (
                output_limit if output_tokens is None else output_tokens
            )
            execution.remaining_provider_tokens = max(0, execution.remaining_provider_tokens - consumed)
        execution.fallback |= error is not None
        state.provider_trace.append(
            ProviderTrace(stage=stage, provider=self.provider.name, status="fallback" if error else "ok",
                          input_tokens=input_tokens, output_tokens=output_tokens, error=error)
        )
