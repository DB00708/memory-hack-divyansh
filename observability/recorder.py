"""Entry point for all records. Never raises.

Round 4 stores, each in its own folder under base_dir:
  ops/      operational log: ids, timings, counts, error codes. No text.
  changes/  memory change log: operation, claim id, before and after keyed hashes, time. No text.
  traces/   local trace store: full text with secrets masked. Every record tagged. One writer, one queue.
            It also keeps the text from before and after each memory change. Forget cleans it.
  Langfuse  not built yet.
"""
from __future__ import annotations

import json
import queue
import re
import sys
import threading
import uuid
from collections import Counter
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterator, Sequence

from assistant import context
from assistant.config import get_config
from observability import schema
from observability.hashing import keyed_hash
from observability.redact import mask_value
from observability.sinks import jsonl

_META = ("schema_version", "record_type", "record_id", "ts", "run_id", "trace_id", "git_sha")


@lru_cache(maxsize=1)
def git_sha() -> str:
    """Read from .git files (also a worktree's). The Docker image has none."""
    try:
        git = Path(__file__).resolve().parent.parent / ".git"
        if git.is_file():
            git = (git.parent / git.read_text().split("gitdir:", 1)[1].strip()).resolve()
        head = (git / "HEAD").read_text().strip()
        if not head.startswith("ref:"):
            return head[:12]
        ref = head.split(None, 1)[1]
        common = git / "commondir"
        base = (git / common.read_text().strip()).resolve() if common.exists() else git
        if (base / ref).exists():
            return (base / ref).read_text().strip()[:12]
        for line in (base / "packed-refs").read_text().splitlines():
            if line.endswith(" " + ref):
                return line[:12]
    except Exception:
        pass
    return "unknown"


def _root(tag: str) -> str:
    """A part id is "<message_id>#<n>"."""
    return tag.split("#", 1)[0]


def _hit(tags: Sequence[str], ids: set[str]) -> bool:
    """A deleted part also removes records tagged with its message, and the reverse."""
    roots = {_root(i) for i in ids if "#" in i}
    return any(t in ids or t in roots or _root(t) in ids for t in tags)


def _normal(text: str) -> str:
    # Undo escapes from JSON held inside a string, such as tool-call arguments.
    text = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), text)
    text = text.replace('\\"', '"').replace("\\n", " ").replace("\\t", " ")
    return " ".join(text.casefold().split())


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, dict):
        for key, item in value.items():
            yield str(key)
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)
    elif value is not None:
        yield str(value)


def _contains(line: str, record: dict | None, needles: list[str]) -> bool:
    if not needles:
        return False
    if record is None:
        texts = [_normal(line)]
    else:
        texts = [_normal(s) for k, v in record.items() if k not in _META for s in _strings(v)]
    return any(n in t for n in needles for t in texts)


def _parse(line: str) -> dict | None:
    try:
        record = json.loads(line)
        return record if isinstance(record, dict) else None
    except ValueError:
        return None


class JsonlRecorder:
    def __init__(self, base_dir: str | Path | None = None, *, enabled: bool | None = None,
                 content: str | None = None):
        cfg = get_config()
        self.base_dir = Path(base_dir or cfg.obs_dir)
        self.enabled = cfg.obs_enabled if enabled is None else enabled
        self.content = content or cfg.obs_content
        self.stats: Counter = Counter()      # errors, refused_untagged, refused_deleted
        self._reported: dict = {}
        self._warned = False
        self._lock = threading.Lock()        # guards the files and the deleted ids
        self._deleted: dict[str, set[str]] = {}
        self._queue: queue.Queue = queue.Queue()
        threading.Thread(target=self._write_traces, name="trace-writer", daemon=True).start()

    # ------------------------------------------------------------ records ----
    def llm_call(self, record: dict[str, Any], tags: Sequence[str]) -> None:
        self._safely(self._call, "llm_call", record, tags)

    def tool_call(self, record: dict[str, Any], tags: Sequence[str]) -> None:
        self._safely(self._call, "tool_call", record, tags)
        self._safely(lambda: context.add_step(
            "tool_call", tool=record.get("tool"), latency_ms=record.get("latency_ms"),
            ok=bool(record.get("ok", not record.get("error")))))

    def request(self, record: dict[str, Any]) -> None:
        def write() -> None:
            self._operational("request", record, [])
            if record.get("error"):          # the message goes to the trace store only
                self._trace("request_error", {"endpoint": record.get("endpoint"),
                                              "label": record.get("label"),
                                              "error": record["error"]}, [record.get("label")])
        self._safely(write)

    def memory_change(self, *, operation: str, item_id: str, source_message_id: str,
                      before: Any = None, after: Any = None, reason: str = "") -> None:
        # `reason` is free text, so it is not stored. The before and after text goes to the local trace
        # store only (masked, tagged by ids), where a forget deletes and scans it.
        def write() -> None:
            if not self.enabled:
                return
            row = self._base("memory_change")
            row.update(change_id=uuid.uuid4().hex[:16], operation=schema.identifier(operation),
                       claim_id=schema.identifier(item_id),
                       source_message_id=schema.identifier(source_message_id),
                       before_hash=keyed_hash(before), after_hash=keyed_hash(after))
            self._append("changes", row)
            if before is not None or after is not None:
                self._trace("memory_change", {"label": schema.identifier(operation), "before": before,
                                              "after": after}, [item_id, source_message_id])
        self._safely(write)

    # ------------------------------------------------- queue, delete, scan ----
    def flush(self) -> None:
        def write() -> None:
            self._queue.join()
            if self.enabled and dict(self.stats) != self._reported:
                self._reported = dict(self.stats)
                self._append("ops", {**self._base("recorder_stats"), "counts": self._reported})
        self._safely(write)

    def delete_traces(self, ids: Sequence[str], needles: Sequence[str]) -> int:
        """Delete every record tagged with an id, then every record that holds a needle.
        Later records tagged with a deleted id are refused. Returns the number deleted."""
        deleted = 0
        try:
            wanted = {i for i in ids if i}
            words = [n for n in map(_normal, needles) if len(n) >= 2]
            self._queue.join()                  # empty the queue before deleting
            with self._lock:                    # one step: refuse late records, then delete
                self._deleted.setdefault(context.run_id(), set()).update(wanted)
                for path in self._trace_files():
                    try:
                        keep, dropped = [], 0
                        for line in jsonl.read_lines(path):
                            record = _parse(line)
                            # A broken line cannot be checked by tag, so it goes: missing beats exposing.
                            if record is None or _hit(record.get("tags") or [], wanted) \
                                    or _contains(line, record, words):
                                dropped += 1
                            else:
                                keep.append(line)
                        if dropped:
                            jsonl.rewrite(path, keep)
                            deleted += dropped
                    except Exception as exc:    # the leak scan will still report these records
                        self._error(exc)
        except Exception as exc:
            self._error(exc)
        return deleted

    def scan_traces(self, needles: Sequence[str]) -> list[str]:
        """Ids of trace records that hold a needle. A file that cannot be read counts as a hit."""
        found: list[str] = []
        try:
            words = [n for n in map(_normal, needles) if len(n) >= 2]
            self._queue.join()
            with self._lock:
                for path in self._trace_files():
                    try:
                        for number, line in enumerate(jsonl.read_lines(path), 1):
                            record = _parse(line)
                            if _contains(line, record, words):
                                found.append((record or {}).get("record_id") or f"{path.name}:{number}")
                    except Exception as exc:
                        self._error(exc)
                        found.append(f"scan_error:{path.name}")
        except Exception as exc:
            self._error(exc)
            found.append("scan_error")
        return found

    # ----------------------------------------------------------- internal ----
    def _trace_files(self) -> list[Path]:
        folder = self.base_dir / "traces"
        return sorted(folder.glob("*.jsonl*")) if folder.exists() else []

    def _base(self, record_type: str) -> dict[str, Any]:
        ctx = context.current()
        return {"schema_version": schema.SCHEMA_VERSION, "record_type": record_type,
                "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                "run_id": ctx.run_id if ctx else context.run_id(),
                "trace_id": ctx.trace_id if ctx else None, "git_sha": git_sha()}

    def _append(self, store: str, row: dict) -> None:
        with self._lock:
            jsonl.append(self.base_dir / store / f"{row['run_id']}.jsonl", row)

    def _call(self, record_type: str, record: dict, tags: Sequence[str]) -> None:
        if record_type == "tool_call" and "ok" not in record:
            record = {**record, "ok": not record.get("error")}
        self._operational(record_type, record, tags)
        self._trace(record_type, record, tags)

    def _operational(self, record_type: str, record: dict, tags: Sequence[str]) -> None:
        if not self.enabled:
            return
        row = self._base(record_type)
        row.update(schema.operational(record))
        if record_type == "llm_call":
            row["ok"] = not record.get("error_code")
        row["tags"] = [t for t in tags or [] if context.safe_id(t)]
        self._append("ops", row)

    def _trace(self, record_type: str, record: dict, tags: Sequence[str]) -> None:
        ctx = context.current()
        if not self.enabled or self.content == "none" or (ctx and not ctx.text_allowed):
            return
        clean = [t for t in tags or [] if context.safe_id(t)]
        if not clean:
            self.stats["refused_untagged"] += 1
            return
        row = self._base(record_type)
        row["record_id"] = uuid.uuid4().hex[:16]
        row["tags"] = list(dict.fromkeys(clean))
        for key in ("endpoint", "label", "purpose", "tool", "error_code"):
            if record.get(key) is not None:
                row[key] = mask_value(record[key])
        for key in schema.TEXT_FIELDS:
            if record.get(key) is not None:
                row[key] = mask_value(record[key])      # a copy: later changes by the caller do not reach it
        self._queue.put(row)

    def _write_traces(self) -> None:
        while True:
            row = self._queue.get()
            try:
                with self._lock:
                    if _hit(row["tags"], self._deleted.get(row["run_id"], set())):
                        self.stats["refused_deleted"] += 1
                    else:
                        jsonl.append(self.base_dir / "traces" / f"{row['run_id']}.jsonl", row)
            except Exception as exc:
                self._error(exc)
            finally:
                self._queue.task_done()

    def _safely(self, fn, *args) -> None:
        try:
            fn(*args)
        except Exception as exc:
            self._error(exc)

    def _error(self, exc: BaseException) -> None:
        self.stats["errors"] += 1
        if not self._warned:
            self._warned = True      # class name only: the message could hold text
            print(f"warning: a log record was lost ({type(exc).__name__})", file=sys.stderr)
