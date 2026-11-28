"""Per-request state, held in a ContextVar (LLD section 3), and the safe trace (D7)."""
from __future__ import annotations

import contextlib
import contextvars
import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Iterator, Sequence

# (calls, input tokens, seconds) per endpoint. Source: docs/CONTRACTS.md "Limits".
LIMITS: dict[str, tuple[int, int, float]] = {
    "message": (2, 10_000, 30.0),
    "answer": (2, 4_000, 30.0),
    "act": (12, 60_000, 90.0),
}

TRACE_KEYS = ("step", "kind", "purpose", "memory_ids", "tool", "input_tokens", "latency_ms", "ok")
# Names and ids only: no spaces, no "@", bounded length. Callers must not build ids from memory text.
_ID = re.compile(r"[A-Za-z0-9_.:#/\-]{1,80}")


def safe_id(value: Any) -> str | None:
    return value if isinstance(value, str) and _ID.fullmatch(value) else None


@dataclass
class RequestContext:
    endpoint: str
    label: str              # message id, or a generated id for answer and act
    run_id: str
    trace_id: str
    deadline: float         # time.monotonic()
    calls: int = 0
    input_tokens: int = 0   # kit estimate
    steps: list = field(default_factory=list)
    text_allowed: bool = True   # False: the trace store gets nothing for the rest of this request
    started: float = field(default_factory=time.monotonic)
    lock: Any = field(default_factory=threading.Lock, repr=False)

    def time_left(self) -> float:
        return self.deadline - time.monotonic()


_current: contextvars.ContextVar[RequestContext | None] = contextvars.ContextVar("request", default=None)
_run_lock = threading.Lock()
_run_id = ""


def _make_run_id() -> str:
    return f"run-{time.strftime('%y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"


def new_run() -> str:
    """Start a new run. Call on every reset()."""
    global _run_id
    with _run_lock:
        _run_id = _make_run_id()
        return _run_id


def run_id() -> str:
    global _run_id
    with _run_lock:
        if not _run_id:
            _run_id = _make_run_id()
        return _run_id


def current() -> RequestContext | None:
    return _current.get()


@contextlib.contextmanager
def request(endpoint: str, label: str = "", recorder: Any = None) -> Iterator[RequestContext]:
    """One HTTP request. With a recorder, writes one request record at the end."""
    if endpoint not in LIMITS:
        raise ValueError(f"unknown endpoint: {endpoint}")
    trace_id = uuid.uuid4().hex[:16]
    ctx = RequestContext(endpoint=endpoint, label=label or f"{endpoint}-{trace_id[:8]}", run_id=run_id(),
                         trace_id=trace_id, deadline=time.monotonic() + LIMITS[endpoint][2])
    token = _current.set(ctx)
    error: BaseException | None = None
    try:
        yield ctx
    except BaseException as exc:
        error = exc
        raise
    finally:
        if recorder is not None:
            recorder.request({
                "endpoint": ctx.endpoint, "label": ctx.label, "ok": error is None,
                "error_code": type(error).__name__ if error else None,
                "error": str(error) if error else None,
                "latency_ms": int((time.monotonic() - ctx.started) * 1000),
                "calls": ctx.calls, "estimated_input_tokens": ctx.input_tokens,
            })
        _current.reset(token)


def ids_only() -> None:
    """Stop text reaching the trace store for the rest of this request.
    Round 4: "The forget call's own trace never stores text. It stores ids only." """
    ctx = current()
    if ctx:
        ctx.text_allowed = False


def add_step(kind: str, *, purpose: str | None = None, memory_ids: Sequence[str] = (),
             tool: str | None = None, input_tokens: int | None = None,
             latency_ms: int | None = None, ok: bool = True) -> None:
    ctx = current()
    if ctx is None:
        return
    with ctx.lock:
        ctx.steps.append({
            "step": len(ctx.steps) + 1, "kind": kind, "purpose": purpose,
            "memory_ids": list(memory_ids), "tool": tool, "input_tokens": input_tokens,
            "latency_ms": latency_ms, "ok": ok,
        })


def _int_or_none(value: Any) -> int | None:
    return value if type(value) is int else None


def safe_trace() -> list[dict[str, Any]]:
    """Ids and counts only (D7). Built from an allow-list; anything else is left out."""
    ctx = current()
    if ctx is None:
        return []
    with ctx.lock:
        steps = list(ctx.steps)
    return [{
        "step": _int_or_none(s.get("step")),
        "kind": safe_id(s.get("kind")),
        "purpose": safe_id(s.get("purpose")),
        "memory_ids": [m for m in s.get("memory_ids", []) if safe_id(m)],
        "tool": safe_id(s.get("tool")),
        "input_tokens": _int_or_none(s.get("input_tokens")),
        "latency_ms": _int_or_none(s.get("latency_ms")),
        "ok": bool(s.get("ok")),
    } for s in steps]
