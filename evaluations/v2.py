"""Run V2 evaluation with a fixed multi-source comparator and opt-in hosted calls."""

import argparse
import hashlib
import json
import os
import platform
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean, median
from unittest.mock import patch

from .run import EVALUATIONS, _percentile, evaluate_case, summarize

from app.investigation import InvestigationLimits
from app.providers import provider_from_environment
from fixtures import ANCHOR, fixture_clock


def git_revision():
    try:
        revision = subprocess.run(["git", "rev-parse", "HEAD"], cwd=EVALUATIONS.parent, check=True,
                                  capture_output=True, text=True, timeout=3).stdout.strip()
        status = subprocess.run(["git", "--no-optional-locks", "status", "--porcelain"],
                                cwd=EVALUATIONS.parent, check=True, capture_output=True, text=True, timeout=3)
        return {"commit": revision, "working_tree_modified": bool(status.stdout.strip())}
    except (OSError, subprocess.SubprocessError):
        return {"commit": None, "working_tree_modified": None}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", choices=("regression", "heldout", "all"), default="all")
    parser.add_argument("--provider", choices=("simulated", "openai", "gemini"), default="simulated")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--max-provider-calls", type=int, default=6)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--require-pass", action="store_true")
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be a positive number of scenarios")
    if not 1 <= args.max_provider_calls <= 12:
        parser.error("--max-provider-calls must be between 1 and 12")

    files = {"regression": ("scenarios.json",), "heldout": ("heldout.json",),
             "all": ("scenarios.json", "heldout.json")}[args.suite]
    scenarios = [item for name in files for item in json.loads((EVALUATIONS / name).read_text(encoding="utf-8"))]
    if args.limit is not None:
        scenarios = scenarios[:args.limit]
    remote, limits = None, None
    if args.provider != "simulated":
        if args.limit is None:
            parser.error("Hosted evaluation requires an explicit --limit to bound provider usage")
        with patch.dict(os.environ, {"PAYOPS_AI_PROVIDER": args.provider}):
            remote = provider_from_environment()
        if not getattr(remote, "configured", False):
            parser.error(f"Set up the {args.provider} model and credentials in the environment first")
        limits = InvestigationLimits(max_provider_calls=args.max_provider_calls)

    with fixture_clock():
        results = [evaluate_case(item, remote=remote, limits=limits, compare=True) for item in scenarios]
    summary = summarize(results)
    multi_latency = [row["multisource_ms"] for row in results]
    total_tools = sum(row["tool_count"] for row in results)
    token_totals = [row["token_consumption"] for row in results if row["token_consumption"] is not None]
    summary.update(
        mode="hosted_model" if remote else "adaptive_simulated_and_mocked_faults",
        model=getattr(remote, "model", None),
        provider=args.provider,
        multisource_correct=sum(row["multisource_correct"] for row in results),
        multisource_median_ms=round(median(multi_latency), 3),
        multisource_p95_ms=_percentile(multi_latency, 0.95),
        multisource_mean_tool_count=round(mean(row["multisource_tools"] for row in results), 2),
        mean_tool_count=round(total_tools / len(results), 2),
        redundant_tool_rate=sum(row["redundant_tools"] for row in results) / max(total_tools, 1),
        provider_fallback_rate=sum(row["provider_fallback"] for row in results) / len(results),
        token_consumption=sum(token_totals) if token_totals else None,
    )
    if remote:
        summary["single_pass_real_llm"] = {
            "correct": sum(row["single_pass_correct"] for row in results),
            "provider_errors": sum(row["single_pass_error"] is not None for row in results),
            "median_ms": round(median(row["single_pass_ms"] for row in results), 3),
            "reported_tokens": sum((row["single_pass_input_tokens"] or 0) + (row["single_pass_output_tokens"] or 0)
                                   for row in results),
        }
        summary["agentic_real_llm"] = "measured"
        summary["estimated_cost"] = None
    payload = {
        "generated_at": datetime.now(UTC).isoformat(),
        "environment": {"os": platform.platform(), "python": platform.python_version(), "database": "SQLite",
                        "scenario_clock": ANCHOR.isoformat()},
        "revision": git_revision(),
        "configuration": {"suite": args.suite, "dataset_sha256": hashlib.sha256(
            json.dumps(scenarios, sort_keys=True).encode()).hexdigest(), "limit": args.limit,
            "max_provider_calls_per_case": args.max_provider_calls if remote else 0,
            "max_single_pass_calls_per_case": 1 if remote else 0},
        "summary": summary,
        "scenarios": results,
    }
    destination = args.output or EVALUATIONS / ("hosted-results.json" if remote else "v2-results.json")
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))
    for row in results:
        if not row["task_complete"] or row["unsupported_claims"]:
            print(f"{row['id']}: {row['actual']} (expected {row['expected']}), {row['tool_path']}")
    return int(args.require_pass and (summary["task_complete"] != len(results) or summary["unsupported_claims"] > 0))


if __name__ == "__main__":
    raise SystemExit(main())
