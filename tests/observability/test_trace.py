import json

from assistant import context
from observability.recorder import JsonlRecorder

MARK = "giraffe marker"


def test_marker_never_reaches_the_safe_trace(tmp_path):
    rec = JsonlRecorder(tmp_path, enabled=True, content="masked")
    with context.request("act"):
        context.add_step("llm_call", purpose="plan", memory_ids=["c1", MARK], input_tokens=3, latency_ms=2)
        rec.tool_call({"tool": "tool_a", "args": {"text": MARK}, "result": MARK, "error": MARK}, ["c1"])
        rec.tool_call({"tool": MARK, "args": {}}, ["c1"])
        rec.memory_change(operation="x", item_id="c1", source_message_id="m1", before=MARK, after=MARK)
        trace = context.safe_trace()
    assert MARK not in json.dumps(trace)
    assert all(set(step) == set(context.TRACE_KEYS) for step in trace)
    assert [s["tool"] for s in trace] == [None, "tool_a", None]
    assert trace[0]["memory_ids"] == ["c1"] and trace[1]["ok"] is False
    assert context.safe_trace() == []
