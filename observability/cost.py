"""Langfuse token buckets and cost (LLD 6.6). Buckets do not overlap. Unknown stays absent."""
from __future__ import annotations

from typing import Any


def buckets(usage: dict[str, Any]) -> tuple[dict[str, int], list[str]]:
    """(usage_details, marks). A detail larger than its total is left out and marked."""
    details: dict[str, int] = {}
    marks: list[str] = []
    for total_key, detail_key, name, detail_name in (
            ("prompt", "cached", "input", "input_cached_tokens"),
            ("completion", "reasoning", "output", "output_reasoning_tokens")):
        total, detail = usage.get(total_key), usage.get(detail_key)
        if total is None:
            continue
        if detail is not None and detail > total:
            marks.append(f"{detail_key}_exceeds_{total_key}")
            detail = None
        if detail is None:
            details[name] = total
        else:
            details[name] = total - detail
            details[detail_name] = detail
    return details, marks


def cost_details(usage: dict[str, Any]) -> dict[str, float] | None:
    cost = usage.get("cost_usd")
    return None if cost is None else {"total": cost}
