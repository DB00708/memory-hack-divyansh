"""Record shapes. The operational log is built from these allow-lists, so free text cannot reach it."""
from __future__ import annotations

from typing import Any

from assistant.context import safe_id

SCHEMA_VERSION = "1.0"
DROPPED = "[DROPPED]"

ID_FIELDS = ("endpoint", "label", "purpose", "prompt_id", "prompt_version", "model_requested",
             "model_returned", "reasoning_effort", "finish_reason", "tool", "error_code")
NUMBER_FIELDS = ("call_index", "temperature", "max_tokens", "estimated_input_tokens", "calls_left",
                 "tokens_left", "latency_ms", "status", "calls", "result_size", "cost_usd")
USAGE_FIELDS = ("prompt", "cached", "completion", "reasoning", "total", "cost_usd")
# The only record fields that may hold full text, in the local trace store.
TEXT_FIELDS = ("input", "output", "args", "result", "error", "before", "after")


def number(value: Any) -> int | float | None:
    return value if type(value) in (int, float) else None


def identifier(value: Any) -> str | None:
    if value in (None, ""):
        return None
    return safe_id(value) or DROPPED


def operational(record: dict) -> dict:
    """Ids, timings, counts, error codes. No text."""
    out: dict[str, Any] = {k: identifier(record[k]) for k in ID_FIELDS if k in record}
    out.update({k: number(record[k]) for k in NUMBER_FIELDS if k in record})
    if "ok" in record:
        out["ok"] = bool(record["ok"])
    if record.get("error") and not out.get("error_code"):
        out["error_code"] = "error"
    if "tool_names" in record:
        out["tool_names"] = [identifier(n) for n in record["tool_names"] or []]
    if "memory_refs" in record:
        out["memory_refs"] = [{"id": identifier(r.get("id")), "estimated_tokens": number(r.get("estimated_tokens"))}
                              for r in record["memory_refs"] or []]
    if "usage" in record:
        usage = record["usage"] or {}
        out["usage"] = {k: number(usage.get(k)) for k in USAGE_FIELDS}
    return out
