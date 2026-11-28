import json

from assistant import context
from observability.hashing import keyed_hash
from observability.recorder import JsonlRecorder

# All values below are made up.
MARK = "zebra-marker"


def make(tmp_path, **kw):
    return JsonlRecorder(tmp_path, **{"enabled": True, "content": "masked", **kw})


def text_of(tmp_path, store):
    return "".join(p.read_text(encoding="utf-8") for p in (tmp_path / store).glob("*.jsonl"))


def call(text, **extra):
    return {"purpose": "extract", "input": [{"role": "user", "content": text}], "output": None, **extra}


def test_ops_and_change_logs_hold_no_text(tmp_path):
    rec = make(tmp_path)
    with context.request("message", "m1", recorder=rec):
        rec.llm_call(call(MARK, error=f"failed: {MARK}", error_code="ModelTimeout",
                          finish_reason=f"free {MARK}"), ["m1", "c1"])
        rec.tool_call({"tool": "tool_a", "args": {"q": MARK}, "result": MARK, "ok": True}, ["m1"])
        rec.memory_change(operation="close", item_id="c1", source_message_id="m1",
                          before={"value": MARK}, after={"value": "new " + MARK}, reason=MARK)
    rec.flush()
    assert MARK not in text_of(tmp_path, "ops") + text_of(tmp_path, "changes")
    assert MARK in text_of(tmp_path, "traces")
    row = json.loads(text_of(tmp_path, "changes"))
    assert row["claim_id"] == "c1" and row["before_hash"] == keyed_hash({"value": MARK})
    assert row["before_hash"] != row["after_hash"] and keyed_hash(None) is None


def test_untagged_records_are_refused(tmp_path):
    rec = make(tmp_path)
    with context.request("act"):
        rec.llm_call(call(MARK), [])
        rec.tool_call({"tool": "t", "args": MARK}, ["", "has a space"])
    rec.flush()
    assert text_of(tmp_path, "traces") == ""
    assert rec.stats["refused_untagged"] == 2


def test_delete_by_tag_then_late_records_refused(tmp_path):
    rec = make(tmp_path)
    with context.request("message", "m1"):
        for _ in range(50):                       # still in the queue when delete starts
            rec.llm_call(call("first"), ["m1", "c1"])
        rec.llm_call(call("keep me"), ["m2"])
        rec.llm_call(call("claim tag"), ["m3", "c9"])
    assert rec.delete_traces(["m1#1", "c9"], []) == 51
    assert "keep me" in text_of(tmp_path, "traces") and "first" not in text_of(tmp_path, "traces")
    with context.request("act"):
        rec.llm_call(call("late"), ["c9"])
    rec.flush()
    assert "late" not in text_of(tmp_path, "traces")
    assert rec.stats["refused_deleted"] == 1
    context.new_run()                             # a reset starts with no deleted ids
    with context.request("message", "m1"):
        rec.llm_call(call("new run"), ["m1"])
    rec.flush()
    assert "new run" in text_of(tmp_path, "traces")


def test_needle_scan_and_delete_across_runs(tmp_path):
    rec = make(tmp_path)
    with context.request("act"):
        rec.tool_call({"tool": "t", "args": {"arguments": json.dumps({"to": "Café  Blue"})}}, ["x1"])
        rec.llm_call(call('said "Blue Door" twice'), ["x2"])
    context.new_run()
    with context.request("act"):
        rec.llm_call(call("unrelated"), ["x3"])
    assert len(rec.scan_traces(["café blue"])) == 1
    assert len(rec.scan_traces(['"blue door"'])) == 1
    assert rec.scan_traces(["", "a"]) == []       # too short to be a needle
    assert rec.delete_traces([], ["café blue", "blue door"]) == 2
    assert rec.scan_traces(["café blue", "blue door"]) == []
    assert "unrelated" in text_of(tmp_path, "traces")


def test_unreadable_store_is_not_clean(tmp_path, monkeypatch):
    rec = make(tmp_path)
    with context.request("act"):
        rec.llm_call(call("x"), ["x1"])
    rec.flush()

    def boom(_):
        raise OSError
    monkeypatch.setattr("observability.recorder.jsonl.read_lines", boom)
    assert rec.scan_traces(["anything"])


def test_forget_request_stores_ids_only(tmp_path):
    rec = make(tmp_path)
    with context.request("message", "m7", recorder=rec):
        context.ids_only()
        rec.llm_call(call(MARK), ["m7"])
    rec.flush()
    assert text_of(tmp_path, "traces") == ""
    assert "m7" in text_of(tmp_path, "ops")


def test_content_none_and_masking_before_disk(tmp_path):
    rec = make(tmp_path / "a", content="none")
    with context.request("act"):
        rec.llm_call(call(MARK), ["x"])
    rec.flush()
    assert text_of(tmp_path / "a", "traces") == ""
    rec = make(tmp_path / "b")
    with context.request("act"):
        rec.llm_call(call("OTP is 998877"), ["x"])
    rec.flush()
    assert "998877" not in text_of(tmp_path / "b", "traces")


def test_request_error_message_goes_to_traces_only(tmp_path):
    rec = make(tmp_path)
    try:
        with context.request("answer", recorder=rec):
            raise ValueError(MARK)
    except ValueError:
        pass
    rec.flush()
    assert MARK not in text_of(tmp_path, "ops") and "ValueError" in text_of(tmp_path, "ops")
    assert MARK in text_of(tmp_path, "traces")
