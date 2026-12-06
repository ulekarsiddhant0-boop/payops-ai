"""Measure representative operations against a fresh 10,000-payment workspace."""

import argparse
import json
import math
import os
import platform
import statistics
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.providers import SimulatedProvider


def sample(operation):
    start = perf_counter()
    try:
        operation()
        failed = False
    except Exception as exc:
        print(f"Benchmark operation failed: {type(exc).__name__}: {exc}")
        failed = True
    return ((perf_counter() - start) * 1000, failed)


def measure(operation, count, concurrency=1):
    started = perf_counter()
    if concurrency == 1:
        readings = [sample(operation) for _ in range(count)]
    else:
        with ThreadPoolExecutor(max_workers=concurrency) as workers:
            readings = list(workers.map(lambda _: sample(operation), range(count)))
    elapsed = perf_counter() - started
    ordered = sorted(value for value, _ in readings)
    return {
        "requests": count,
        "concurrency": concurrency,
        "median_ms": round(statistics.median(ordered), 2),
        "p95_ms": round(ordered[math.ceil(count * 0.95) - 1], 2),
        "errors": sum(failed for _, failed in readings),
        "requests_per_second": round(count / elapsed, 2),
    }


def run(size):
    with tempfile.TemporaryDirectory(prefix="payops-benchmark-") as work_dir:
        app = create_app(Settings(database_url=str(Path(work_dir) / "bench.sqlite3"), auto_seed=False,
                                  investigations_per_minute=60),
                         provider=SimulatedProvider())
        with TestClient(app) as client:
            client.post("/api/session", json={"role": "admin"}).raise_for_status()
            seed = measure(lambda: client.post("/api/simulation/seed", json={
                "count": size, "seed": 42,
            }).raise_for_status(), 1)
            if seed["errors"]:
                raise RuntimeError("Could not seed benchmark dataset.")
            client.get("/api/overview").raise_for_status()
            overview = measure(lambda: client.get("/api/overview").raise_for_status(), 25)
            filtered = measure(lambda: client.get("/api/payments", params={
                "status": "captured", "limit": 25, "page": 3,
            }).raise_for_status(), 80, concurrency=8)
            reconciliation = measure(lambda: client.post("/api/reconciliation/runs", json={}).raise_for_status(), 12)
            reconciliation["records_per_second_at_median"] = round(size * 1000 / reconciliation["median_ms"], 2)
            def investigate():
                report = client.post("/api/investigations", json={
                    "question": "Why did payment PAY-1042 fail?", "payment_id": "PAY-1042",
                }).raise_for_status().json()
                if report["status"] != "completed" or report["confidence"] != "confirmed":
                    raise RuntimeError(f"Investigation did not confirm the fixture: {report['termination_reason']}")

            investigation = measure(investigate, 25)
    report = {
        "generated_at": datetime.now(UTC).isoformat(),
        "environment": {"platform": platform.platform(), "machine": platform.machine(),
                        "cpu": platform.processor(), "logical_cpu_count": os.cpu_count(),
                        "python": platform.python_version(), "database": "SQLite",
                        "transport": "FastAPI in-process HTTP test transport", "provider": "simulated"},
        "dataset_payments": size,
        "seed": seed,
        "overview": overview,
        "filtered_payments": filtered,
        "reconciliation": reconciliation,
        "investigation": investigation,
        "limitations": ("Fresh database, one merchant, simulated provider, no network latency, single local process. "
                        "The benchmark raises the investigation quota to 60 requests per minute."),
    }
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--size", type=int, default=10_000, choices=range(48, 10_001), metavar="48–10000")
    parser.add_argument("--output", type=Path, default=Path("docs/benchmark-v2.json"))
    options = parser.parse_args()
    results = run(options.size)
    output = json.dumps(results, indent=2)
    options.output.write_text(output + "\n", encoding="utf-8")
    print(output)
    if any(results[key]["errors"] for key in ("seed", "overview", "filtered_payments", "reconciliation", "investigation")):
        raise SystemExit(1)
