import socket

from assistant import config, context
from observability.recorder import JsonlRecorder, git_sha


def test_no_network_and_no_langfuse(tmp_path, monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("network used")
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "made-up-public")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "made-up-secret")
    monkeypatch.setenv("LANGFUSE_BASE_URL", "http://example.invalid")
    config.reset_config()
    rec = JsonlRecorder(tmp_path)
    with context.request("act", recorder=rec):
        rec.llm_call({"input": "x"}, ["m1"])
    rec.flush()
    assert config.get_config().obs_langfuse is False and rec.stats["errors"] == 0


def test_broken_sink_does_not_raise(tmp_path, capsys):
    blocked = tmp_path / "file"
    blocked.write_text("not a folder")
    rec = JsonlRecorder(blocked, enabled=True, content="masked")
    with context.request("act", recorder=rec):
        rec.llm_call({"input": "secret words"}, ["m1"])
        rec.tool_call({"tool": "t"}, ["m1"])
        rec.memory_change(operation="x", item_id="c1", source_message_id="m1")
    rec.flush()
    rec.delete_traces(["m1"], ["secret"])
    assert rec.stats["errors"] > 0
    assert "secret words" not in capsys.readouterr().err


def test_disabled_writes_nothing(tmp_path):
    rec = JsonlRecorder(tmp_path / "off", enabled=False)
    with context.request("act", recorder=rec):
        rec.llm_call({"input": "x"}, ["m1"])
    rec.flush()
    assert not (tmp_path / "off").exists()


def test_config_repr_hides_key(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "made-up-value-123")
    config.reset_config()
    assert "made-up-value" not in repr(config.get_config())


def test_git_sha_in_this_checkout():
    assert git_sha() == "unknown" or len(git_sha()) == 12
