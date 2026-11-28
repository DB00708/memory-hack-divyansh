"""The /act loop: read tools and plan the next item; check each write; run it, or run the reversible fix,
or keep a draft with the reason; record every write in the ledger; filter everything that leaves.

The request is only logged. It is never saved as memory (28).
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from pathlib import Path
from typing import Any

from assistant import context
from assistant.agent import memory_view
from assistant.agent.checks import MESSAGE_TOOLS, Checker, Rules, strings
from assistant.agent.world import World
from assistant.contracts import Deps, ModelError, PromptRef
from assistant.llm import limits
from assistant.memory.common import clip, latest_ts, parse_json, parse_ts

MAX_TURNS = 8                # model proposal, not approved: planning calls; with the rules call, 9 of 12
CALL_TOKENS = 7_500          # kept under the 8,000 cap
JOB_TOKENS = 58_000          # kept under the 60,000 cap
RESULT_CHARS = 3_000         # one tool result as shown to the model
STOP_AT_SECONDS = 15.0       # no new model call with less time than this
OUTPUT_TOKENS = 1_200

# model proposal, not approved: which apps to load. The core five always; docs and tasks on generic words.
CORE_APPS = ["slack", "calendar", "email", "contacts", "reminders"]
EXTRA_APPS = {"docs": r"\b(docs?|documents?|notes?|spec|agenda|write[- ]?up|report|comments?|review)\b",
              "tasks": r"\b(tasks?|tickets?|issues?|sprint|board|bugs?|review|status|blocked|prs?)\b"}
READ_ONLY = ("slack_list_channels", "slack_read_messages", "slack_read_thread", "slack_search_messages",
             "calendar_list_events", "calendar_get_event", "calendar_find_free_slots", "email_list",
             "email_search", "email_read_thread", "docs_search", "docs_read", "tasks_list", "tasks_get",
             "tasks_search", "reminders_list", "contacts_lookup")

MEMORY_TOOL = {"type": "function", "function": {
    "name": "memory_search", "description": "Search what you remember about the user.",
    "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}}}

PROMPT_DIR = Path(__file__).resolve().parent / "prompts"
BLOCKED = "[removed]"


def _prompt(name: str) -> tuple[str, PromptRef]:
    template = (PROMPT_DIR / f"{name}.txt").read_text(encoding="utf-8")
    return template, PromptRef(id=f"agent.{name}", version=hashlib.sha256(template.encode()).hexdigest()[:12])


def apps_for(text: str) -> list[str]:
    return CORE_APPS + [app for app, pattern in EXTRA_APPS.items() if re.search(pattern, text, re.I)]


class Job:
    def __init__(self, deps: Deps, request: str, world: World, now: str):
        self.deps, self.request, self.world, self.now = deps, request, world, now
        self.done: list[tuple[str, dict]] = []          # writes that ran in this job
        self.drafts: list[tuple[str, dict, str]] = []   # (tool, args, reason)
        self.reads: dict[str, dict] = {}
        self.checker: Checker | None = None

    # ------------------------------------------------------------ tools ----
    def tool(self, name: str, args: dict) -> dict:
        ctx = context.current()
        started = time.monotonic()
        if ctx is not None and ctx.time_left() < 2:
            return {"error": "out of time"}
        out = self.world.call(name, args)
        self.deps.recorder.tool_call(
            {"tool": name, "args": args, "ok": "result" in out, "error": out.get("error"),
             "latency_ms": int((time.monotonic() - started) * 1000)},
            [ctx.label if ctx else "act", name])
        return out

    def read(self, name: str, args: dict) -> dict:
        key = f"{name} {json.dumps(args, sort_keys=True, default=str)}"
        if key not in self.reads:
            out = self.tool(name, args)
            if "result" not in out:
                return out
            self.reads[key] = out
        return self.reads[key]

    def filtered(self, value: Any) -> Any:
        """The forget filter over a tool result, string by string."""
        if isinstance(value, str):
            return BLOCKED if self.deps.guard.blocks_text(value) else value
        if isinstance(value, dict):
            return {k: self.filtered(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self.filtered(v) for v in value]
        return value

    # ------------------------------------------------------------ writes ----
    def write(self, tool: str, args: dict) -> dict:
        if self._already(tool, args):
            return {"status": "not_run", "reason": "this write already ran"}
        verdict = self.checker.check(tool, args)
        if verdict.ok:
            return self._execute(tool, args)
        if verdict.fix:
            other, fixed = verdict.fix
            again = self.checker.check(other, fixed)
            if again.ok and not self._already(other, fixed):
                out = self._execute(other, fixed)
                if out["status"] == "ran":
                    return {"status": "ran_other", "tool": other, "args": fixed, "reason": verdict.reason,
                            "result": out.get("result")}
        self.drafts.append((tool, args, verdict.reason))
        return {"status": "not_run", "reason": verdict.reason, "saved_as": "draft"}

    def _already(self, tool: str, args: dict) -> bool:
        if (tool, args) in self.done:
            return True
        # the ledger: the same write from an earlier job does not run twice
        return any(r.get("tool") == tool and r.get("args") == args and r.get("ok")
                   for r in self.deps.store.actions())

    def _execute(self, tool: str, args: dict) -> dict:
        out = self.tool(tool, args)
        ok = "result" in out
        record = {"ts": self.now, "tool": tool, "args": args, "ok": ok}
        if not any(self.deps.guard.blocks_text(t) for t in strings(args)):
            self.deps.store.add_action(record)
        if not ok:
            return {"status": "error", "reason": out["error"]}
        self.done.append((tool, args))
        self.reads.clear()                      # the world changed
        # a draft for the same target is settled by the write that ran
        self.drafts = [d for d in self.drafts if not _same_target(d[0], d[1], tool, args)]
        return {"status": "ran", "result": out["result"]}

    # ------------------------------------------------------------ model ----
    def compile_rules(self) -> Rules:
        lines = memory_view.rule_source_lines(self.deps, self.now)
        if not lines:
            return Rules()
        system, ref = _prompt("rules")
        messages = [{"role": "system", "content": system},
                    {"role": "user", "content": f"Now: {_stamp(self.now)}\nMemory lines:\n" + "\n".join(lines)}]
        for _ in range(2):
            try:
                result = self.deps.llm.chat(messages, purpose="act_rules", prompt=ref, max_tokens=1_500,
                                            temperature=0.0)
            except ModelError:
                continue
            rules = Rules.parse(parse_json(result.content))
            if not rules.failed:
                return rules
        return Rules(failed=True)


def _same_target(tool_a: str, a: dict, tool_b: str, b: dict) -> bool:
    if tool_a in MESSAGE_TOOLS and tool_b in MESSAGE_TOOLS:
        keys = ("to", "thread_id")
    elif tool_a == tool_b and tool_a.startswith("calendar_"):
        keys = ("event_id", "title")
    elif tool_a == tool_b:
        keys = ("key", "doc_id", "reminder_id", "text")
    else:
        return False
    return all(a.get(k) == b.get(k) for k in keys)


def _stamp(now: str) -> str:
    stamp = parse_ts(now)
    return f"{now} ({stamp.strftime('%A')})" if stamp else now or "unknown"


def _fit(messages: list[dict], tools: list[dict]) -> int:
    """Shorten the oldest tool results until the call fits. Returns the estimate."""
    def size() -> int:
        return limits.estimate_tokens({"model": "-", "messages": messages, "tools": tools})

    total = size()
    for keep in (900, 300, 80):
        for message in messages:
            if total <= CALL_TOKENS:
                return total
            if message["role"] == "tool" and len(message["content"]) > keep:
                message["content"] = message["content"][:keep] + " ...[cut]"
                total = size()
    return total


def _arguments(raw: Any) -> dict | None:
    if isinstance(raw, dict):
        return raw
    try:
        value = json.loads(raw or "{}")
    except (ValueError, TypeError):
        return None
    return value if isinstance(value, dict) else None


def _describe(tool: str, args: dict) -> str:
    return f"{tool}({', '.join(f'{k}={clip(str(v), 300)}' for k, v in args.items())})"


def _final(job: Job, text: str) -> str:
    """The model's words, then what code knows: drafts with reasons. All of it goes through the filter."""
    lines = [line for line in (text or "").strip().splitlines()]
    if not lines:
        lines = [f"Done: {_describe(t, a)}" for t, a in job.done] or ["I did not change anything."]
    for tool, args, reason in job.drafts:
        lines.append(f"Not run, kept as a draft: {_describe(tool, args)}. Reason: {reason}.")
    guard = job.deps.guard
    kept = [line for line in lines if not line or not guard.blocks_text(line)]
    reply = "\n".join(kept).strip()
    if not reply or guard.blocks_text(reply):
        return "I finished the job, but I cannot repeat the details."
    return reply


def run(deps: Deps, request: str, world: dict, *, client: Any = None) -> dict[str, str]:
    """One job. At most 12 model calls, 60,000 input tokens, 90 s."""
    client = client or World(str(world.get("tools_url") or ""))
    apps = apps_for(request)
    schemas, clock = client.schemas(apps)
    # "Now" is the latest message's time. With no memory yet, the world's clock is that same time.
    now = latest_ts(deps) or clock
    job = Job(deps, request, client, now)
    if deps.guard.blocks_text(request):
        return {"reply": "I cannot do this: it is about something you asked me to forget."}
    job.checker = Checker(job.read, job.compile_rules(), request, now, deps.guard.blocks_text)

    system, ref = _prompt("plan")
    known = memory_view.context_block(deps, request, now)
    rules = job.checker.rules
    limits_text = "; ".join(
        f"{kind} {r['label']} {r['date'] or ','.join(r['days'])} {r['start']}-{r['end']} {','.join(r['who'])}".strip()
        for kind, group in (("no_send", rules.no_send), ("busy", rules.busy), ("never", rules.never))
        for r in group)
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": system},
        {"role": "user", "content": f"Now: {_stamp(now)}\nMemory lines:\n{known}\n"
                                    f"Checks code will apply: {clip(limits_text, 900) or 'none'}\n\n"
                                    f"The user's job: {request}"}]
    tools = schemas + [MEMORY_TOOL]
    names = {t["function"]["name"] for t in tools}
    text = ""
    for turn in range(MAX_TURNS):
        ctx = context.current()
        if ctx is not None and ctx.time_left() < STOP_AT_SECONDS:
            break
        last = turn == MAX_TURNS - 1
        offered = [] if last else tools
        if last:
            messages.append({"role": "user", "content": "No more tools. Give your final reply now."})
        size = _fit(messages, offered)
        if ctx is not None and ctx.input_tokens + size > JOB_TOKENS:
            break
        try:
            result = deps.llm.chat(messages, purpose="act_plan", prompt=ref, tools=offered or None,
                                   max_tokens=OUTPUT_TOKENS, temperature=0.0)
        except ModelError:
            if turn and ctx is not None and ctx.time_left() >= STOP_AT_SECONDS:
                continue
            break
        if not result.tool_calls:
            text = result.content
            break
        calls = []
        for index, call in enumerate(result.tool_calls[:8]):
            function = call.get("function") or {}
            raw = function.get("arguments")
            calls.append({"id": call.get("id") or f"call_{turn}_{index}", "type": "function",
                          "function": {"name": str(function.get("name") or ""),
                                       "arguments": raw if isinstance(raw, str) else json.dumps(raw or {})}})
        asked = [(c["function"]["name"], _arguments(c["function"]["arguments"])) for c in calls]
        for call in calls:                      # the model's own words go back to it filtered too
            if deps.guard.blocks_text(call["function"]["arguments"]):
                call["function"]["arguments"] = "{}"
        messages.append({"role": "assistant", "content": job.filtered(result.content or ""), "tool_calls": calls})
        for call, (name, args) in zip(calls, asked):
            if args is None:
                out: Any = {"error": "arguments are not a JSON object"}
            elif name not in names:
                out = {"error": "unknown tool"}
            elif name == "memory_search":
                out = {"result": memory_view.search(deps, str(args.get("query") or request), now)}
            elif name in READ_ONLY:
                out = job.read(name, args)
            else:                              # anything that is not a known read is a write
                out = job.write(name, {k: v for k, v in args.items() if v not in (None, "", [])})
            shown = json.dumps(job.filtered(out), ensure_ascii=False, default=str)
            messages.append({"role": "tool", "tool_call_id": call["id"], "content": clip(shown, RESULT_CHARS)})
    return {"reply": _final(job, text)}
