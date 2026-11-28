from assistant import context
from observability.cost import buckets, cost_details
from observability.recorder import JsonlRecorder
from observability.report import summarise


def test_buckets_do_not_overlap():
    details, marks = buckets({"prompt": 100, "cached": 30, "completion": 50, "reasoning": 20})
    assert details == {"input": 70, "input_cached_tokens": 30, "output": 30, "output_reasoning_tokens": 20}
    assert marks == [] and sum(details.values()) == 150


def test_unknown_stays_absent():
    assert buckets({"prompt": 10, "cached": None, "completion": None})[0] == {"input": 10}
    assert cost_details({"cost_usd": None}) is None
    assert cost_details({"cost_usd": 0.0}) == {"total": 0.0}


def test_detail_larger_than_total():
    details, marks = buckets({"prompt": 10, "cached": 11})
    assert details == {"input": 10} and marks == ["cached_exceeds_prompt"]


def test_report_marks_partial_totals(tmp_path):
    rec = JsonlRecorder(tmp_path, enabled=True, content="none")
    with context.request("answer", recorder=rec):
        for index, cached in ((1, 5), (2, None)):
            rec.llm_call({"call_index": index, "latency_ms": index * 10, "estimated_input_tokens": 7,
                          "usage": {"prompt": 10, "cached": cached}}, ["m1"])
        rec.llm_call({"error_code": "BudgetExceeded"}, ["m1"])
    rec.flush()
    out = summarise(tmp_path / "ops" / f"{context.run_id()}.jsonl")
    answer = out["endpoints"]["answer"]
    assert (answer["calls_sent"], answer["calls_refused"], answer["errors"]) == (2, 1, 0)
    assert answer["tokens"]["prompt"] == 20 and answer["tokens"]["cached"] == 5
    assert "cached" in answer["partial_totals"] and answer["tokens"]["reasoning"] is None
    assert answer["call_latency_ms"] == {"p50": 10, "p95": 20}
