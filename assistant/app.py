"""Wires the modules to the kit's four methods. Owned by the manager thread.

Rules that live here: every request runs in a request context, the returned trace comes from
context.safe_trace() (ids and counts only, decision D7), and no error text reaches the console
(v3-4: server logs stay text-free).
"""
from __future__ import annotations

import importlib
import sys
from typing import Any

from assistant import context
from assistant.contracts import AllowAll, Deps, Guard, ModelClient, Recorder, Store
from assistant.llm.client import HttpModelClient
from assistant.memory import ingest, recall
from assistant.memory.store import SqliteStore
from observability.recorder import JsonlRecorder

UNKNOWN = "I don't know."


def _optional(module: str):
    """A module that another build task has not delivered yet returns None. Real import errors still raise."""
    try:
        return importlib.import_module(module)
    except ModuleNotFoundError as error:
        if error.name == module:
            return None
        raise


def _report(endpoint: str, error: Exception) -> None:
    print(f"{endpoint} failed: {type(error).__name__}", file=sys.stderr, flush=True)


def _strings(value: Any):
    if isinstance(value, str):
        yield value
    elif isinstance(value, (dict, list)):
        for item in (value.values() if isinstance(value, dict) else value):
            yield from _strings(item)


class App:
    def __init__(self, *, store: Store | None = None, llm: ModelClient | None = None,
                 recorder: Recorder | None = None, guard: Guard | None = None) -> None:
        self.recorder = recorder or JsonlRecorder(None)
        self.store = store or SqliteStore()
        self.llm = llm or HttpModelClient(self.recorder)
        self._fixed_guard = guard
        self.deps = Deps(self.store, self.llm, self.recorder, guard or self._new_guard())
        context.new_run()

    def _new_guard(self) -> Guard:
        module = _optional("assistant.memory.guard")
        return module.ForgetGuard(self.store) if module else AllowAll()

    def reset(self) -> None:
        self.recorder.flush()
        self.store.reset()
        context.new_run()
        self.deps.guard = self._fixed_guard or self._new_guard()

    def _no_text_if_forgotten(self, asked: str) -> None:
        """A new question may name a forgotten thing. The local logs then get no text for this request."""
        if self.deps.guard.blocks_text(asked):
            context.ids_only()

    def add_message(self, message: dict) -> None:
        with context.request("message", str(message.get("id", "")), recorder=self.recorder):
            self._no_text_if_forgotten(" 
 ".join(_strings(message)))
            try:
                ingest.handle_message(self.deps, message)
            except Exception as error:      # the harness never resends: keep serving the next request
                _report("message", error)

    def answer(self, question: str) -> dict[str, Any]:
        with context.request("answer", recorder=self.recorder):
            self._no_text_if_forgotten(question)
            try:
                out = recall.answer(self.deps, question)
            except Exception as error:      # abstaining scores 0; a crash or a guess is worse
                _report("answer", error)
                out = {"answer": UNKNOWN, "evidence": []}
            return {"answer": out.get("answer", UNKNOWN), "evidence": out.get("evidence", []),
                    "trace": context.safe_trace()}

    def act(self, request: str, world: dict) -> dict[str, Any]:
        with context.request("act", recorder=self.recorder):
            self._no_text_if_forgotten(request)
            agent = _optional("assistant.agent")
            if agent is None:
                return {"reply": "Actions are not built yet.", "trace": context.safe_trace()}
            try:
                out = agent.run(self.deps, request, world)
            except Exception as error:
                _report("act", error)
                out = {"reply": "I could not complete this request."}
            return {"reply": out.get("reply", ""), "trace": context.safe_trace()}
