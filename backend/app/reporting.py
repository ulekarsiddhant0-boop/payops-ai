"""Publish approved aggregate fields from recorded evaluation artifacts."""

import json
from pathlib import Path
from typing import Annotated

from pydantic import AwareDatetime, BaseModel, Field


Count = Annotated[int, Field(ge=0)]
Milliseconds = Annotated[float, Field(ge=0, allow_inf_nan=False)]
ARTIFACTS = ("results.json", "v2-results.json", "hosted-results.json")


class EvaluationSummary(BaseModel):
    id: str
    generated_at: AwareDatetime
    mode: Annotated[str, Field(min_length=1, max_length=100)]
    model: Annotated[str, Field(max_length=100)] | None = None
    scenario_count: Annotated[int, Field(gt=0, le=500)]
    root_correct: Count
    citation_correct: Count
    task_complete: Count
    policy_compliance: Count
    unsupported_claims: Count
    median_ms: Milliseconds
    p95_ms: Milliseconds
    token_consumption: Count | None = None
    baseline_correct: Count
    multisource_correct: Count | None = None


def evaluation_summaries(directory: Path) -> list[EvaluationSummary]:
    runs = []
    for filename in ARTIFACTS:
        try:
            with (directory / filename).open("rb") as source:
                content = source.read(2_000_001)
            if len(content) > 2_000_000:
                continue
            data = json.loads(content)
            run = EvaluationSummary.model_validate({
                **data["summary"], "id": Path(filename).stem, "generated_at": data["generated_at"],
            })
            scores = (run.root_correct, run.citation_correct, run.task_complete, run.policy_compliance,
                      run.baseline_correct, run.multisource_correct or 0)
            if all(score <= run.scenario_count for score in scores):
                runs.append(run)
        except (OSError, ValueError, TypeError, KeyError):
            continue
    return sorted(runs, key=lambda item: item.generated_at, reverse=True)
