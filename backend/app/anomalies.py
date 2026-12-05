"""Explainable merchant-level detection over comparable 24-hour windows."""
from __future__ import annotations

from datetime import datetime, timedelta
from statistics import median

from .db import Connection
from .domain import iso


SIGNALS = {
    "failure_spike": ("Payment failure spike", "percent", 8),
    "refund_spike": ("Unusual refund frequency", "percent", 5),
    "settlement_delay": ("Settlement delay spike", "count", 1),
    "duplicate_spike": ("Duplicate webhook spike", "count", 1),
    "volume_spike": ("Unexpected payment volume", "count", 8),
}


def _buckets(conn: Connection, merchant: str, now: datetime) -> list[dict]:
    windows = []
    for index in range(8):
        end = now - timedelta(days=index)
        start = end - timedelta(days=1)
        windows.append((index, iso(start), iso(end)))
    cte = "WITH periods(index_id,start_at,end_at) AS (VALUES " + ",".join(["(?,?,?)"] * len(windows)) + ") "
    args = [value for row in windows for value in row] + [merchant]
    payment_rows = conn.execute(
        cte + """SELECT index_id, COUNT(p.id) AS total,
            SUM(CASE WHEN p.status='failed' THEN 1 ELSE 0 END) AS failures
            FROM periods w LEFT JOIN payments p
            ON p.merchant_id=? AND p.created_at>=w.start_at AND p.created_at<w.end_at
            GROUP BY index_id""", args,
    )
    payments = {row["index_id"]: (row["total"], row["failures"]) for row in payment_rows}
    sources = {
        "refund_spike": ("refunds", "occurred_at", "COUNT(DISTINCT r.payment_id)", "r.status='processed'"),
        "settlement_delay": ("settlements", "due_at", "COUNT(r.id)", "(r.settled_at IS NULL OR r.settled_at>r.due_at)"),
        "duplicate_spike": ("payment_events", "occurred_at", "COALESCE(SUM(r.received_count-1),0)", "r.received_count>1"),
    }
    counts = {}
    for key, (table, date, expression, eligibility) in sources.items():
        query = cte + f"""SELECT index_id,{expression} AS total
            FROM periods w LEFT JOIN {table} r
            ON r.merchant_id=? AND r.{date}>=w.start_at AND r.{date}<w.end_at AND {eligibility}
            GROUP BY index_id"""
        counts[key] = {row["index_id"]: row["total"] for row in conn.execute(query, args)}
    buckets = []
    for index, start_at, end_at in windows:
        total, failures = payments[index]
        buckets.append({
            "start": start_at, "end": end_at, "volume_spike": total,
            "failure_spike": 100 * failures / max(total, 1),
            "refund_spike": 100 * counts["refund_spike"][index] / max(total, 1),
            "settlement_delay": counts["settlement_delay"][index],
            "duplicate_spike": counts["duplicate_spike"][index],
        })
    return buckets


def detect(conn: Connection, merchant: str, now: datetime) -> list[dict]:
    buckets = _buckets(conn, merchant, now)
    current, *history = buckets
    productive_days = sum(row["volume_spike"] >= 3 for row in history)
    results = []
    for kind, (label, unit, floor) in SIGNALS.items():
        if unit == "percent" and (current["volume_spike"] < 12 or productive_days < 3):
            continue
        baseline_samples = [
            row[kind] for row in history if row["volume_spike"] >= 3 or unit == "count"
        ]
        baseline = median(baseline_samples)
        dispersion = median([abs(value - baseline) for value in baseline_samples])
        threshold = baseline + max(floor, 3 * 1.4826 * dispersion)
        observed = current[kind]
        low_threshold = max(0, baseline - max(floor, 3 * 1.4826 * dispersion))
        direction = "low" if kind == "volume_spike" and productive_days >= 3 and observed < low_threshold else "high"
        if direction == "low":
            threshold = low_threshold
        elif observed < threshold:
            continue
        severity = "high" if kind in {"failure_spike", "settlement_delay"} else "medium"
        suffix = "%" if unit == "percent" else ""
        threshold_type = "below" if direction == "low" else "at or above"
        summary = f"{observed:.1f}{suffix} in the latest 24 hours, {threshold_type} the {threshold:.1f}{suffix} threshold."
        results.append({
            "id": f"ANO-{kind}-{now:%Y%m%d}", "merchant_id": merchant, "kind": kind, "type": kind,
            "label": label, "title": label, "severity": severity, "summary": summary, "direction": direction,
            "window_start": current["start"], "window_end": current["end"], "created_at": current["end"], "detected_at": current["end"],
            "observed": round(observed, 2), "baseline": round(baseline, 2), "threshold": round(threshold, 2), "unit": unit,
            "series": [{"date": row["end"][:10], "value": round(row[kind], 2)} for row in reversed(buckets)],
        })
    return results

