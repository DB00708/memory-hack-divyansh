import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from assistant import config, context          # noqa: E402


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    """Tests never use real keys, and Langfuse stays off."""
    for name in list(os.environ):
        if any(n in name.upper() for n in ("KEY", "SECRET", "TOKEN", "LANGFUSE", "OPENAI", "OBS_", "PASSWORD")):
            monkeypatch.delenv(name)
    monkeypatch.setenv("OBS_LANGFUSE", "0")
    config.reset_config()
    context.new_run()
    yield
    config.reset_config()
