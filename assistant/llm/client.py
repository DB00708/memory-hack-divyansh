"""chat(): budget check, one HTTP attempt, usage parsing, record. No automatic retry (LLD section 5)."""
from __future__ import annotations

import json
import socket
import time
import urllib.error
import urllib.request
from dataclasses import asdict
from typing import Any, Sequence

from assistant import context
from assistant.config import Config, get_config
from assistant.contracts import (LLMResult, MemoryRef, ModelError, ModelHTTPError,
                                 ModelResponseError, ModelTimeout, PromptRef, Recorder, Usage)
from assistant.llm import limits


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would send the key to another address."""
    def redirect_request(self, *args, **kwargs):
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def _count(value: Any) -> int | None:
    return value if type(value) is int and value >= 0 else None


def parse_usage(raw: Any) -> Usage:
    """None means not reported. Never 0 for unknown."""
    if not isinstance(raw, dict):
        return Usage()
    prompt_details = raw.get("prompt_tokens_details")
    completion_details = raw.get("completion_tokens_details")
    cost = raw.get("cost")
    return Usage(
        prompt=_count(raw.get("prompt_tokens")),
        cached=_count(prompt_details.get("cached_tokens")) if isinstance(prompt_details, dict) else None,
        completion=_count(raw.get("completion_tokens")),
        reasoning=_count(completion_details.get("reasoning_tokens")) if isinstance(completion_details, dict) else None,
        total=_count(raw.get("total_tokens")),
        cost_usd=float(cost) if type(cost) in (int, float) else None,
    )


class HttpModelClient:
    def __init__(self, recorder: Recorder, config: Config | None = None):
        self.recorder = recorder
        self._config = config

    @property
    def config(self) -> Config:
        return self._config or get_config()

    def chat(self, messages: list[dict[str, Any]], *, purpose: str, prompt: PromptRef,
             memory_refs: Sequence[MemoryRef] = (), tools: list[dict[str, Any]] | None = None,
             max_tokens: int = 500, temperature: float = 0.2,
             reasoning_effort: str = "none") -> LLMResult:
        ctx = context.current()
        if ctx is None:
            raise ModelError("model call outside a request context")
        cfg = self.config
        payload: dict[str, Any] = {
            "model": cfg.model, "messages": messages, "max_tokens": max_tokens,
            "temperature": temperature, "reasoning": {"effort": reasoning_effort},
        }
        if tools:
            payload["tools"] = tools
        memory_ids = [m.id for m in memory_refs]
        record: dict[str, Any] = {
            "endpoint": ctx.endpoint, "label": ctx.label, "purpose": purpose,
            "prompt_id": prompt.id, "prompt_version": prompt.version,
            "model_requested": cfg.model, "model_returned": None,
            "reasoning_effort": reasoning_effort, "temperature": temperature, "max_tokens": max_tokens,
            "tool_names": [t.get("function", {}).get("name") for t in tools or []],
            "input": messages, "output": None, "finish_reason": None,
            "memory_refs": [{"id": m.id, "estimated_tokens": m.estimated_tokens} for m in memory_refs],
            "usage": asdict(Usage()), "estimated_input_tokens": None, "latency_ms": None,
            "status": None, "error": None, "error_code": None,
        }
        estimate: int | None = None
        sent = False
        started = time.monotonic()
        ok = False
        try:
            estimate = limits.estimate_tokens(payload)
            record["estimated_input_tokens"] = estimate
            if not cfg.base_url:
                raise ModelError("OPENAI_BASE_URL is not set")
            body = json.dumps(payload).encode("utf-8")
            timeout = limits.reserve(ctx, estimate)
            record["call_index"] = ctx.calls
            sent = True
            started = time.monotonic()
            status, raw = self._post(cfg, body, timeout)
            record["status"] = status
            result = self._parse(raw, int((time.monotonic() - started) * 1000))
            record.update(model_returned=result.model_returned, finish_reason=result.finish_reason,
                          usage=asdict(result.usage), latency_ms=result.latency_ms,
                          output={"content": result.content, "tool_calls": result.tool_calls})
            ok = True
            return result
        except Exception as exc:
            code = type(exc).__name__
            if isinstance(exc, ModelHTTPError):
                record["status"] = exc.status
                code = f"{code}:{exc.status}"
                record["error"] = f"{exc}: {exc.body}"      # masked by the recorder
            else:
                record["error"] = str(exc)
            record["error_code"] = code
            if sent:
                record["latency_ms"] = int((time.monotonic() - started) * 1000)
            raise
        finally:
            record["calls_left"], record["tokens_left"] = limits.remaining(ctx)
            context.add_step("llm_call", purpose=purpose, memory_ids=memory_ids,
                             input_tokens=estimate, latency_ms=record["latency_ms"], ok=ok)
            # Tags: the request's message id plus every memory that went into the prompt.
            self.recorder.llm_call(record, [ctx.label, *memory_ids])

    @staticmethod
    def _post(cfg: Config, body: bytes, timeout: float) -> tuple[int, bytes]:
        try:
            req = urllib.request.Request(f"{cfg.base_url}/chat/completions", data=body, method="POST")
            req.add_header("Content-Type", "application/json")
            req.add_header("Authorization", f"Bearer {cfg.api_key}")
            with _OPENER.open(req, timeout=timeout) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as exc:
            try:
                text = exc.read(2000).decode("utf-8", "replace")
            except Exception:
                text = ""
            raise ModelHTTPError(exc.code, _mask_error(text)) from None
        except (TimeoutError, socket.timeout):
            raise ModelTimeout(f"no reply within {timeout:.1f} s") from None
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, (TimeoutError, socket.timeout)):
                raise ModelTimeout(f"no reply within {timeout:.1f} s") from None
            raise ModelHTTPError(0, _mask_error(str(exc.reason))) from None
        except Exception as exc:   # bad URL, dropped connection, broken reply
            raise ModelHTTPError(0, type(exc).__name__) from None

    @staticmethod
    def _parse(raw: bytes, latency_ms: int) -> LLMResult:
        try:
            out = json.loads(raw)
            choice = out["choices"][0]
            message = choice["message"]
            return LLMResult(
                content=message.get("content") or "",
                tool_calls=message.get("tool_calls") or [],
                finish_reason=choice.get("finish_reason") or "",
                usage=parse_usage(out.get("usage")),
                latency_ms=latency_ms,
                model_returned=out.get("model") or "",
            )
        except Exception:
            raise ModelResponseError("model reply has no usable choices") from None


def _mask_error(text: str) -> str:
    from observability.redact import mask_text
    return mask_text(text)
