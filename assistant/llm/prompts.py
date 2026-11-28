"""Prompt id and template version. Each module keeps its own templates and calls prompt_ref()."""
from __future__ import annotations

import hashlib

from assistant.contracts import PromptRef


def prompt_ref(prompt_id: str, template: str) -> PromptRef:
    """Version = first 12 characters of the SHA-256 of the unfilled template."""
    return PromptRef(prompt_id, hashlib.sha256(template.encode("utf-8")).hexdigest()[:12])
