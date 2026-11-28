"""Masking for the local trace store (round 4): "secrets only: keys, passwords, codes, card and ID
numbers. Personal facts stay readable". When unsure, hide ("missing things is better than exposing").
If masking fails, the whole value becomes [DROPPED]. Raw text is never the fallback.

Known gap: a secret written with no key shape, keyword or long number is not found.
"""
from __future__ import annotations

import os
import re
from typing import Any

SECRET, NUMBER, DROPPED = "[SECRET]", "[NUMBER]", "[DROPPED]"
_ENV_NAMES = ("KEY", "SECRET", "TOKEN", "PASSWORD")

_KEY_SHAPES = [re.compile(p, re.S) for p in (
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)",
    r"\b(?:sk|pk|rk)[-_][A-Za-z0-9_\-]{8,}",
    r"\b(?:gh[pousr]_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{20,})",
    r"\bxox[abprs]-[A-Za-z0-9\-]{8,}",
    r"\bAKIA[0-9A-Z]{16}\b",
    r"\bAIza[0-9A-Za-z_\-]{20,}",
    r"\beyJ[A-Za-z0-9_\-]{6,}\.[A-Za-z0-9_\-]{6,}\.[A-Za-z0-9_\-]*",
    r"(?i)\bbearer\s+[A-Za-z0-9._~+/\-]{8,}=*",
    r"(?<=://)[^/\s:@]+:[^/\s@]+(?=@)",
    r"(?i)(?<=[?&])(?:token|key|api_key|apikey|secret|sig|signature|password|code|auth)=[^&\s\"']+",
)]

# "password is ...", "api key: ...". Quoted: the whole quote. Unquoted: to the end of the clause.
_PHRASE = re.compile(
    r"(?i)((?:password|passwd|passcode|passphrase|pwd|secret|api[ _\-]?key|access[ _\-]?token|"
    r"refresh[ _\-]?token|token)[\"']?\s*(?:is\b|was\b|=|:|->)\s*)"
    r"(\"[^\"\n]*\"|'[^'\n]*'|[^,;\n\"'}]+?(?=[,;\n\"'}]|\.\s|\.?$))", re.M)
# "password hunter2!" with no "is" or ":"
_BARE = re.compile(r"(?i)\b((?:password|passwd|passcode|pwd)\s+)((?=\S*[\d!@#$%^&*])[^\s,;\"']+)")
# "OTP is 482913", "gate code 4821#": the value must hold a digit
_CODE = re.compile(
    r"(?i)\b((?:otp|pin|cvv|cvc|code|passcode)(?:\s+(?:number|no\.?))?[\"']?\s*(?:is\b|was\b|=|:|->|-)?\s*[\"']?)"
    r"((?=[A-Z\-]*\d)[A-Z0-9][A-Z0-9\-]{2,}#?)")
# "passport no. K1234567", "account number: AB12 3456"
_LABELLED_ID = re.compile(
    r"(?i)\b((?:passport|aadhaar|aadhar|pan|ssn|licen[cs]e|account|acct|a/c|iban|card|id(?=\s*(?:number|no|num|card)))"
    r"(?:\s+(?:card|number|no\.?|num|id|#))*[\"']?\s*(?:is\b|was\b|=|:|#|-)?\s*[\"']?)"
    r"((?=[A-Z0-9\-]*\d)[A-Z0-9][A-Z0-9\-]{3,}(?:[ \-]\d{2,})*)")
_ID_SHAPES = [re.compile(p) for p in (
    r"\b[A-Z]{5}\d{4}[A-Z]\b",                    # PAN
    r"\b[A-Z]\d{7}\b",                            # passport
    r"(?<!\d)\d{3}-\d{2}-\d{4}(?!\d)",            # SSN
    r"(?<!\d)\d{4}[ \-]\d{4}[ \-]\d{4}(?!\d)",    # 12-digit national id
    r"\b[A-Z]{2}\d{2}[A-Z0-9]{11,30}\b",          # IBAN
)]
# Card and account numbers: 9 or more digits, single spaces or hyphens allowed.
_LONG_DIGITS = re.compile(r"(?<![A-Za-z0-9_])\+?\d(?:[ \-]?\d){8,}(?![A-Za-z0-9_])")
_ISO = re.compile(r"(?<!\d)\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+\-]\d{2}:?\d{2})?)?(?!\d)")
_SECRET_FIELD = re.compile(
    r"(?i)(password|passwd|pwd|passcode|secret|client_secret|api[_\-]?key|authorization|"
    r"access[_\-]?token|refresh[_\-]?token|token|otp|pin|cvv|cvc)")


def _env_secrets() -> list[str]:
    values = {v for k, v in os.environ.items() if len(v) >= 6 and any(n in k.upper() for n in _ENV_NAMES)}
    return sorted(values, key=len, reverse=True)


def _mask(text: str) -> str:
    for value in _env_secrets():
        text = text.replace(value, SECRET)
    for pattern in _KEY_SHAPES:
        text = pattern.sub(SECRET, text)
    text = text.replace("", "").replace("", "")
    dates: list[str] = []

    def hold(match: re.Match) -> str:       # ISO dates stay: needed to debug memory updates
        dates.append(match.group(0))
        return "" + chr(0xE100 + len(dates) - 1) + ""

    text = _ISO.sub(hold, text)
    for pattern in (_PHRASE, _BARE, _CODE):
        text = pattern.sub(lambda m: m.group(1) + SECRET, text)
    text = _LABELLED_ID.sub(lambda m: m.group(1) + NUMBER, text)
    for pattern in _ID_SHAPES:
        text = pattern.sub(NUMBER, text)
    text = _LONG_DIGITS.sub(NUMBER, text)
    return re.sub("(.)", lambda m: dates[ord(m.group(1)) - 0xE100], text)


def mask_text(text: str) -> str:
    try:
        return _mask(text)
    except Exception:
        return DROPPED


def mask_value(value: Any, _depth: int = 0) -> Any:
    """Mask every free-text value, nested ones included. Returns a new JSON-safe structure."""
    try:
        if _depth > 20:
            return DROPPED
        if value is None or isinstance(value, bool):
            return value
        if isinstance(value, str):
            return _mask(value)
        if isinstance(value, (int, float)):
            return NUMBER if _LONG_DIGITS.search(str(value).split(".")[0]) else value
        if isinstance(value, dict):
            out = {}
            for key, item in value.items():
                name = _mask(str(key))
                secret = _SECRET_FIELD.fullmatch(str(key)) and item not in (None, "")
                out[name] = SECRET if secret else mask_value(item, _depth + 1)
            return out
        if isinstance(value, (list, tuple, set)):
            return [mask_value(item, _depth + 1) for item in value]
        return _mask(str(value))
    except Exception:
        return DROPPED
