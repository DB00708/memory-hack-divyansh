"""Run summary from the operational log:  python -m observability.report runs/obs/ops/<run_id>.jsonl"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

from observability.schema import USAGE_FIELDS


def _percentile(values: list[int], fraction: float) -> int | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, math.ceil(fraction * len(ordered)) - 1)]


def _summary(rows: list[dict]) -> dict:
    calls = [r for r in rows if r.get("record_type") == "llm_call"]
    refused = [r for r in calls if r.get("error_code") == "BudgetExceeded"]
    sent = [r for r in calls if r.get("call_index") is not None]
    requests = [r for r in rows if r.get("record_type") == "request"]
    tokens: dict = {}
    partial: list[str] = []
    for field in USAGE_FIELDS:
        values = [(r.get("usage") or {}).get(field) for r in sent]
        known = [v for v in values if v is not None]
        tokens[field] = round(sum(known), 6) if known else None     # unknown is never 0
        if len(known) < len(values):
            partial.append(field)
    latency = [r["latency_ms"] for r in sent if r.get("latency_ms") is not None]
    request_latency = [r["latency_ms"] for r in requests if r.get("latency_ms") is not None]
    return {
        "requests": len(requests),
        "calls_sent": len(sent), "calls_refused": len(refused),
        "errors": sum(1 for r in rows if r.get("error_code") and r.get("error_code") != "BudgetExceeded"),
        "estimated_input_tokens": sum(r.get("estimated_input_tokens") or 0 for r in sent),
        "tokens": tokens, "partial_totals": partial,
        "call_latency_ms": {"p50": _percentile(latency, 0.5), "p95": _percentile(latency, 0.95)},
        "request_latency_ms": {"p50": _percentile(request_latency, 0.5),
                               "p95": _percentile(request_latency, 0.95),
                               "total": sum(request_latency)},
    }


def summarise(path: str | Path) -> dict:
    rows, unreadable = [], 0
    for line in Path(path).read_text(encoding="utf-8").split("\n"):
        if line.strip():
            try:
                rows.append(json.loads(line))
            except ValueError:
                unreadable += 1
    endpoint_of = {r.get("trace_id"): r.get("endpoint") for r in rows if r.get("record_type") == "request"}
    groups: dict[str, list[dict]] = {}
    for row in rows:
        endpoint = row.get("endpoint") or endpoint_of.get(row.get("trace_id"))
        if endpoint:
            groups.setdefault(endpoint, []).append(row)
    stats = [r for r in rows if r.get("record_type") == "recorder_stats"]
    return {"run": _summary(rows),
            "endpoints": {name: _summary(group) for name, group in sorted(groups.items())},
            "recorder": stats[-1]["counts"] if stats else {}, "unreadable_lines": unreadable}


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    print(json.dumps(summarise(sys.argv[1]), indent=2))
