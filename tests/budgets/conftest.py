import os
import sys
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from assistant import config, context          # noqa: E402
from assistant.config import Config            # noqa: E402
from harness import proxy                      # noqa: E402


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    """Tests never use real keys, and Langfuse stays off."""
    for name in list(os.environ):
        if any(n in name.upper() for n in ("KEY", "SECRET", "TOKEN", "LANGFUSE", "OPENAI", "OBS_")):
            monkeypatch.delenv(name)
    monkeypatch.setenv("OBS_LANGFUSE", "0")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    config.reset_config()
    context.new_run()
    yield
    config.reset_config()


@pytest.fixture
def gateway():
    """The kit gateway in mock mode, in this process (it never reads .env this way)."""
    proxy.CFG.clear()
    proxy.CFG.update({"key": "mock", "mock": True, "base": "", "allowed": [config.DEFAULT_MODEL],
                      "max_input": 8000, "tolerance": 2.0, "max_output": 4096, "reasoning": "none",
                      "timeout": 5.0, "log": None})
    proxy.STATE["calls"].clear()
    proxy.STATE["win"] = {"label": "", "phase": "", "calls": 0, "tokens": 0, "budget": 0, "token_budget": 0}
    server = ThreadingHTTPServer(("127.0.0.1", 0), proxy.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield Config(base_url=f"http://127.0.0.1:{server.server_address[1]}/v1", api_key="test-value",
                 model=config.DEFAULT_MODEL, obs_enabled=True, obs_dir="unused", obs_content="masked",
                 obs_langfuse=False)
    server.shutdown()
    server.server_close()
