"""Keyed hashes. Round 4: "The key is a server secret, so nobody can guess a hash from a list of words."
model proposal, not approved: key from MEMORY_HASH_KEY, else a random key for each process."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
from typing import Any

_PROCESS_KEY = secrets.token_bytes(32)


def keyed_hash(value: Any) -> str | None:
    """HMAC-SHA256 of a canonical JSON form. None stays None."""
    if value is None:
        return None
    key = os.environ.get("MEMORY_HASH_KEY", "").encode("utf-8") or _PROCESS_KEY
    text = json.dumps(value, sort_keys=True, ensure_ascii=False, default=repr)
    return hmac.new(key, text.encode("utf-8", "replace"), hashlib.sha256).hexdigest()
