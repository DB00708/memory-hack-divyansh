"""Environment settings, read once (LLD section 2). server.py loads .env before the first read."""
from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache

DEFAULT_MODEL = "deepseek/deepseek-v4.1-flash"   # the only model allowed at runtime


@dataclass(frozen=True)
class Config:
    base_url: str
    api_key: str
    model: str
    obs_enabled: bool
    obs_dir: str
    obs_content: str          # "masked" or "none"
    obs_langfuse: bool

    def __repr__(self) -> str:   # never print the key
        return f"Config(model={self.model!r}, obs_enabled={self.obs_enabled}, obs_content={self.obs_content!r})"


@lru_cache(maxsize=1)
def get_config() -> Config:
    env = os.environ.get
    content = env("OBS_CONTENT", "masked").strip().lower()
    return Config(
        base_url=env("OPENAI_BASE_URL", "").rstrip("/"),   # no hard-coded endpoint (kit rule)
        api_key=env("OPENAI_API_KEY", ""),
        model=env("MODEL", "") or DEFAULT_MODEL,
        obs_enabled=env("OBS_ENABLED", "1") != "0",
        obs_dir=env("OBS_DIR", "") or "runs/obs",
        obs_content="masked" if content == "masked" else "none",   # unknown value: hide
        obs_langfuse=env("OBS_LANGFUSE", "0") == "1",
    )


def reset_config() -> None:
    get_config.cache_clear()
