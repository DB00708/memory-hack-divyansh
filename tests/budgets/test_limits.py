import json
import urllib.request
from dataclasses import replace

import pytest

from assistant import context
from assistant.contracts import (BudgetExceeded, MemoryRef, ModelError, ModelHTTPError,
                                 ModelResponseError, ModelTimeout)
from assistant.llm.client import HttpModelClient, parse_usage
from assistant.llm.limits import estimate_tokens
from assistant.llm.prompts import prompt_ref
from observability.recorder import JsonlRecorder

PROMPT = prompt_ref("test.prompt", "Say {x}")


def msgs(tokens: int = 10):
    return [{"role": "user", "content": "a" * (tokens * 4)}]


@pytest.fixture
def make(gateway, tmp_path):
    recorder = JsonlRecorder(tmp_path, enabled=True, content="masked")

    def build(**changes):
        return HttpModelClient(recorder, config=replace(gateway, **changes)), recorder
    return build


def ops(recorder):
    path = recorder.base_dir / "ops" / f"{context.run_id()}.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def usage_of(gateway):
    with urllib.request.urlopen(gateway.base_url.replace("/v1", "/usage")) as r:
        return json.load(r)


def test_call_through_gateway_and_estimate_matches(make, gateway):
    client, recorder = make()
    tools = [{"type": "function", "function": {"name": "tool_a", "parameters": {"type": "object"}}}]
    messages = [{"role": "system", "content": "नमस्ते " * 20},
                {"role": "assistant", "content": None,
                 "tool_calls": [{"id": "c1", "type": "function",
                                 "function": {"name": "tool_a", "arguments": "{}"}}]},
                {"role": "tool", "tool_call_id": "c1", "content": "done"}]
    with context.request("act", recorder=recorder):
        result = client.chat(messages, purpose="plan", prompt=PROMPT, tools=tools,
                             memory_refs=[MemoryRef("c-1", 5)])
        trace = context.safe_trace()
    assert result.finish_reason == "stop" and result.content.startswith("[mock proxy]")
    assert result.usage.cached is None and result.usage.reasoning is None
    with urllib.request.urlopen(gateway.base_url.replace("/v1", "/calls?since=0")) as r:
        seen = json.load(r)["calls"][-1]
    ours = [row for row in ops(recorder) if row["record_type"] == "llm_call"][0]
    assert ours["estimated_input_tokens"] == seen["estimated_tokens"] == trace[0]["input_tokens"]
    assert ours["calls_left"] == 11 and ours["tool_names"] == ["tool_a"]
    assert seen["stripped"] == []


def test_third_answer_call_refused_and_not_sent(make, gateway):
    client, recorder = make()
    before = usage_of(gateway)["calls"]
    with context.request("answer", recorder=recorder) as ctx:
        client.chat(msgs(), purpose="answer", prompt=PROMPT)
        client.chat(msgs(), purpose="answer", prompt=PROMPT)
        with pytest.raises(BudgetExceeded):
            client.chat(msgs(), purpose="answer", prompt=PROMPT)
        assert ctx.calls == 2
    assert usage_of(gateway)["calls"] - before == 2
    refused = [r for r in ops(recorder) if r.get("error_code") == "BudgetExceeded"]
    assert len([r for r in refused if r["record_type"] == "llm_call"]) == 1


def test_total_and_per_call_caps(make):
    client, recorder = make()
    with context.request("answer", recorder=recorder) as ctx:
        with pytest.raises(BudgetExceeded):
            client.chat(msgs(4001), purpose="answer", prompt=PROMPT)
        client.chat(msgs(3999), purpose="answer", prompt=PROMPT)
        with pytest.raises(BudgetExceeded):
            client.chat(msgs(2), purpose="answer", prompt=PROMPT)
        assert ctx.calls == 1
    with context.request("act", recorder=recorder) as ctx:
        with pytest.raises(BudgetExceeded):
            client.chat(msgs(8001), purpose="plan", prompt=PROMPT)
        assert ctx.calls == 0


def test_estimate_boundary():
    assert estimate_tokens({"messages": msgs(4001)}) == 4001


def test_failed_attempt_counts_and_is_not_retried(make, gateway):
    client, recorder = make(model="other/model")
    before = usage_of(gateway)["rejected"]
    with context.request("message", "m1", recorder=recorder) as ctx:
        with pytest.raises(ModelHTTPError) as err:
            client.chat(msgs(), purpose="extract", prompt=PROMPT)
        assert err.value.status == 403 and ctx.calls == 1
    assert usage_of(gateway)["rejected"] - before == 1


def test_no_time_left_sends_nothing(make):
    client, recorder = make()
    with context.request("message", "m1", recorder=recorder) as ctx:
        ctx.deadline -= 28
        with pytest.raises(BudgetExceeded):
            client.chat(msgs(), purpose="extract", prompt=PROMPT)
        assert ctx.calls == 0


def test_outside_a_request_is_an_error(make):
    client, _ = make()
    with pytest.raises(ModelError):
        client.chat(msgs(), purpose="x", prompt=PROMPT)


@pytest.mark.parametrize("reply, error", [(b"{}", ModelResponseError), (b"not json", ModelResponseError),
                                          (TimeoutError(), ModelTimeout)])
def test_bad_replies(make, monkeypatch, reply, error):
    client, recorder = make()

    def fake_open(*args, **kwargs):
        if isinstance(reply, Exception):
            raise reply
        import io

        class Resp(io.BytesIO):
            status = 200
        return Resp(reply)
    monkeypatch.setattr("assistant.llm.client._OPENER.open", fake_open)
    with context.request("act", recorder=recorder) as ctx:
        with pytest.raises(error):
            client.chat(msgs(), purpose="plan", prompt=PROMPT)
        assert ctx.calls == 1


def test_usage_unknown_stays_none():
    usage = parse_usage({"prompt_tokens": 10, "completion_tokens": 0,
                         "completion_tokens_details": {"reasoning_tokens": 0}})
    assert (usage.prompt, usage.cached, usage.completion, usage.reasoning, usage.cost_usd) == (10, None, 0, 0, None)


def test_prompt_version_is_stable():
    assert prompt_ref("a", "x").version == prompt_ref("a", "x").version
    assert len(prompt_ref("a", "x").version) == 12
