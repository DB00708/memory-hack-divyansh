"""The normaliser: turns quoted words into a canonical value, using the message time.

Canonical forms: date "YYYY-MM-DD", date and time "YYYY-MM-DDTHH:MM", time "HH:MM".
Pure code. No model, no wall clock.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta

from assistant.memory.common import norm_text, parse_ts, tokens

MONTHS = {name: i for i, names in enumerate(
    ["jan january", "feb february", "mar march", "apr april", "may", "jun june", "jul july",
     "aug august", "sep sept september", "oct october", "nov november", "dec december"], 1)
    for name in names.split()}
WEEKDAYS = {name: i for i, names in enumerate(
    ["monday mon", "tuesday tue tues", "wednesday wed", "thursday thu thur thurs", "friday fri",
     "saturday sat", "sunday sun"]) for name in names.split()}
# "sat" and "sun" are ordinary words, so only full names and unambiguous short forms count.
_AMBIGUOUS_DAYS = {"sat", "sun", "wed"}
NUMBER_WORDS = {w: str(i) for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve".split())}

_MONTH_RE = "|".join(sorted(MONTHS, key=len, reverse=True))
_DAY_RE = "|".join(sorted((d for d in WEEKDAYS if d not in _AMBIGUOUS_DAYS), key=len, reverse=True))

CANONICAL_RE = re.compile(r"^(\d{4}-\d{2}-\d{2}([T ]\d{2}:\d{2})?|\d{1,2}:\d{2})")


def _safe_date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _near_year(base: date, month: int, day: int) -> date | None:
    """A date with no year: this year, or next year when this year's is over six months old."""
    found = _safe_date(base.year, month, day)
    if found and (base - found).days > 183:
        found = _safe_date(base.year + 1, month, day)
    return found


def find_date(text: str, ts: str) -> date | None:
    now = parse_ts(ts)
    low = norm_text(text)
    iso = re.search(r"\b(\d{4})-(\d{2})-(\d{2})", low)
    if iso:
        return _safe_date(*(int(g) for g in iso.groups()))
    if now is None:
        return None
    base = now.date()
    m = re.search(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?({_MONTH_RE})\b(?:,?\s+(\d{{4}}))?", low)
    if m:
        day, month, year = int(m[1]), MONTHS[m[2]], m[3]
        return _safe_date(int(year), month, day) if year else _near_year(base, month, day)
    m = re.search(rf"\b({_MONTH_RE})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?\b(?!:)(?:,?\s+(\d{{4}}))?", low)
    if m:
        month, day, year = MONTHS[m[1]], int(m[2]), m[3]
        return _safe_date(int(year), month, day) if year else _near_year(base, month, day)
    m = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)\b", low)
    if m:  # day of month only: this month, or next month when it has passed
        day = int(m[1])
        found = _safe_date(base.year, base.month, day)
        if found is None or found < base:
            year, month = (base.year + 1, 1) if base.month == 12 else (base.year, base.month + 1)
            found = _safe_date(year, month, day)
        return found
    if re.search(r"\bday after tomorrow\b", low):
        return base + timedelta(days=2)
    if re.search(r"\btomorrow\b", low):
        return base + timedelta(days=1)
    if re.search(r"\byesterday\b", low):
        return base - timedelta(days=1)
    if re.search(r"\b(today|tonight|this morning|this evening)\b", low):
        return base
    m = re.search(rf"\b(next\s+)?({_DAY_RE})\b", low)
    if m:  # the next such weekday, today included unless "next" is said
        ahead = (WEEKDAYS[m[2]] - base.weekday()) % 7
        if m[1] and ahead == 0:
            ahead = 7
        return base + timedelta(days=ahead)
    if re.search(r"\bnext week\b", low):
        return base + timedelta(days=7 - base.weekday())
    return None


def find_time(text: str) -> str:
    low = norm_text(text)
    m = re.search(r"\b(\d{1,2})(?::(\d{2}))?\s*([ap])\.?m\b\.?", low)
    if m:
        hour, minute = int(m[1]) % 12, int(m[2] or 0)
        if m[3] == "p":
            hour += 12
        return f"{hour:02d}:{minute:02d}" if int(m[1]) <= 12 and minute < 60 else ""
    m = re.search(r"(?<![\d-])\b([01]?\d|2[0-3]):([0-5]\d)\b", re.sub(r"\d{4}-\d{2}-\d{2}t", " ", low))
    if m:
        return f"{int(m[1]):02d}:{m[2]}"
    if re.search(r"\bnoon\b", low):
        return "12:00"
    return ""


def _time_matches(span: str, wanted: str) -> bool:
    """A time said without am or pm, such as "7:30", may be either half of the day."""
    found = find_time(span)
    if not found:
        return False
    if found == wanted:
        return True
    bare = not re.search(r"\d\s*[ap]\.?m\b|\bnoon\b", norm_text(span))
    hour = int(found[:2])
    return bare and 1 <= hour <= 11 and wanted == f"{hour + 12:02d}{found[2:]}"


def canonical(text: str, ts: str) -> str:
    """Date, date and time, or time found in the words. Empty when there is none."""
    day, clock = find_date(text, ts), find_time(text)
    if day and clock:
        return f"{day.isoformat()}T{clock}"
    if day:
        return day.isoformat()
    return clock


def value_date(value: str) -> date | None:
    """The date inside a canonical value, if the value is a date."""
    m = re.match(r"^(\d{4}-\d{2}-\d{2})", value or "")
    if not m:
        return None
    try:
        return datetime.strptime(m[1], "%Y-%m-%d").date()
    except ValueError:
        return None


def _numbers(text: str) -> set[str]:
    low = norm_text(text)
    found = set(re.findall(r"\d+", low))
    found.update(NUMBER_WORDS[w] for w in re.findall(r"[a-z]+", low) if w in NUMBER_WORDS)
    return found


def check_value(proposed: str, span: str, ts: str) -> tuple[bool, str]:
    """Does the value normalised from the span equal the proposed value? Returns (ok, canonical value)."""
    proposed = (proposed or "").strip()
    if not proposed:
        return False, ""
    if CANONICAL_RE.match(proposed):
        wanted = proposed.replace(" ", "T")[:16]
        if len(wanted) < 5:
            wanted = f"0{wanted}"
        # compare at the grain of the value: a time is checked against the span's time even when
        # the span also says when it starts, and a date against the span's date
        if len(wanted) == 5:
            return _time_matches(span, wanted), wanted
        if len(wanted) == 10:
            day = find_date(span, ts)
            return bool(day) and day.isoformat() == wanted, wanted
        day = find_date(span, ts)
        return bool(day) and day.isoformat() == wanted[:10] and _time_matches(span, wanted[11:]), wanted
    got = canonical(span, ts)
    as_value = canonical(proposed, ts)
    if got and as_value and got == as_value and len(tokens(proposed, keep_stopwords=True)) <= 6:
        return True, got
    # model proposal, not approved: for plain text and numbers, "equals" means every word and
    # number of the value is in the span.
    if proposed.isdigit():
        return proposed in _numbers(span), proposed
    words = tokens(proposed, keep_stopwords=True)
    span_words = set(tokens(span, keep_stopwords=True))
    return bool(words) and all(w in span_words or w in _numbers(span) for w in words), proposed


def mentions_value(text: str, value: str, ts: str) -> bool:
    """Does this text state the value? Used to link assistant copies to a root."""
    if not value:
        return False
    day = value_date(value)
    if day:
        if find_date(text, ts) != day:
            return False
        clock = value[11:16]
        return not clock or find_time(text) in (clock, "")
    if re.match(r"^\d{2}:\d{2}$", value):
        return find_time(text) == value
    if value.isdigit():
        return re.search(rf"(?<!\d){value}(?!\d)", text or "") is not None
    words = tokens(value)
    have = set(tokens(text))
    return bool(words) and all(w in have for w in words)
