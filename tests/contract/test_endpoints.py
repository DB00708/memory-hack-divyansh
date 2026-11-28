"""The kit's four methods keep their response shapes even when the model fails. No network."""
from assistant.app import App
from assistant.contracts import ModelError
from assistant.memory.store import SqliteStore
from observability.recorder import JsonlRecorder


class FailingModel:
    def chat(self, *args, **kwargs):
        raise ModelError("gateway down")


def build(tmp_path):
    return App(store=SqliteStore(embedder=None), llm=FailingModel(), recorder=JsonlRecorder(tmp_path))


def message(i, text):
    return {"id": f"m{i}", "ts": f"2026-11-02T0{i}:00:00+05:30", "type": "chat",
            "turns": [{"role": "user", "content": text}]}


def test_answer_on_empty_memory(tmp_path):
    out = build(tmp_path).answer("What is my locker number?")
    assert set(out) == {"answer", "evidence", "trace"}
    assert isinstance(out["evidence"], list) and isinstance(out["trace"], list)


def test_model_failure_never_raises(tmp_path):
    app = build(tmp_path)
    app.reset()
    app.add_message(message(1, "My locker number is 214."))
    out = app.answer("What is my locker number?")
    assert set(out) == {"answer", "evidence", "trace"}


def test_trace_holds_no_message_text(tmp_path):
    app = build(tmp_path)
    app.add_message(message(2, "The secret word is zebrafish."))
    assert "zebrafish" not in str(app.answer("What is the secret word?")["trace"])


def test_act_shape_and_reset(tmp_path):
    app = build(tmp_path)
    out = app.act("Remind me to buy milk", {"mcp_url": "http://127.0.0.1:9/mcp", "tools_url": "http://127.0.0.1:9/tools"})
    assert set(out) == {"reply", "trace"}
    app.reset()
    assert app.store.parts() == []
