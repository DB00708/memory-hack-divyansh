"""Helpers shared by Remember, Update and Recall: predicate registry, text matching,
time, prompts, token estimate and defensive JSON parsing.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from assistant.contracts import Claim, Deps, Entity, PromptRef
from harness.common import approx_tokens

USER_ID = "user"
USER_WORDS = {"user", "the user", "you", "i", "me", "my", "myself"}


# ------------------------------------------------------------------ registry ----
@dataclass(frozen=True)
class PredicateInfo:
    many: bool                 # registry: one value or many
    shared: bool               # shared slot (others may change it) or personal slot
    qualifier: str             # what the qualifier names
    aliases: tuple[str, ...]   # words in a question that point at this predicate


# model proposal, not approved: predicate list, one/many, shared/personal and question aliases.
# The diagrams name "predicate from enum" and the qualifiers of appointment, deadline and schedule only.
PREDICATES: dict[str, PredicateInfo] = {
    "appointment": PredicateInfo(False, True, "provider", ("appointment",)),
    "deadline": PredicateInfo(False, True, "project", ("deadline", "due")),
    "schedule": PredicateInfo(False, False, "activity", ("schedule", "routine")),
    "event": PredicateInfo(False, True, "event name", ()),
    "travel": PredicateInfo(False, True, "trip", ("flight", "train", "trip", "travel")),
    "responsibility": PredicateInfo(False, True, "project or role", ("owner", "owns", "driving")),
    "task": PredicateInfo(True, False, "what the task is about", ()),
    "request": PredicateInfo(True, True, "who asks and about what", ()),
    "plan": PredicateInfo(True, False, "what the idea or plan is about", ()),
    "preference": PredicateInfo(True, False, "area", ("prefer", "preference", "favourite", "favorite")),
    "standing_rule": PredicateInfo(True, False, "who or what the rule is about", ("rule",)),
    "health": PredicateInfo(True, False, "kind", ("allergy", "allergic", "health")),
    "relationship": PredicateInfo(True, False, "other person", ()),
    "identifier": PredicateInfo(False, False, "which number, code or name", ()),
    "progress": PredicateInfo(False, False, "what is in progress", ("progress",)),
    "attribute": PredicateInfo(False, False, "which attribute", ()),
}


# ------------------------------------------------------------------ text ----
STOPWORDS = frozenset("""a an the and or but of to in on at for with by from is are was were be been am do does did
have has had i me my mine you your yours we our it its this that these those there here what when where which who
whom whose why how much many any some anything something anyone someone will would should could can may might
about again please tell know remember need get got go going not no yes so if then than as up out s t m re ll ve d
time day date week today tomorrow tonight next last new
during before after over under into onto while until since per via between through""".split())


# frequent words that name nothing in particular
COMMON_WORDS = STOPWORDS | frozenset("""user want wants wanted say says said told take takes took make makes made give gave
set move moves moved change changes changed cancel cancels cancelled start starts started meet meets send sent
call calls called like likes prefer prefers plan plans got has have will just also now then new old very more
into over under after before until every each some other per one two first last due off out back keep kept
forget delete remove erase wipe everything anything something nothing thing things stuff
actually really please anywhere don not still currently between among them they their our ours she his her
its who what which about around through during without within look looks looking ask asks asked asking
tell tells telling saying hold memory remember information info detail details told""".split())


def norm_text(text: str) -> str:
    """Casefold, straighten quotes and collapse spaces."""
    text = (text or "").replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    return " ".join(text.casefold().split())


def _stem(word: str) -> str:
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


def tokens(text: str, *, keep_stopwords: bool = False) -> list[str]:
    words = re.findall(r"[^\W_]+", norm_text(text).replace("'s", ""))
    return [_stem(w) for w in words if keep_stopwords or w not in STOPWORDS]


def has_phrase(haystack: str, needle: str) -> bool:
    """Whole-word, case-insensitive containment."""
    needle = norm_text(needle)
    if not needle:
        return False
    return re.search(r"(?<![\w@])" + re.escape(needle) + r"(?!\w)", norm_text(haystack)) is not None


def clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: max(0, limit - 3)] + "..."


def estimate(messages: list[dict[str, Any]]) -> int:
    """The gateway's own estimate for plain chat messages."""
    return approx_tokens(" ".join(str(m.get("content", "")) for m in messages))


# ------------------------------------------------------------------ time ----
def parse_ts(ts: str) -> datetime | None:
    try:
        value = datetime.fromisoformat((ts or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    return value


def sort_key(ts: str) -> tuple[float, str]:
    value = parse_ts(ts)
    if value is None:
        return (0.0, ts or "")
    if value.tzinfo is None:
        return (value.replace(tzinfo=datetime.now().astimezone().tzinfo).timestamp(), ts)
    return (value.timestamp(), ts)


def latest_ts(deps: Deps) -> str:
    """"Now" is the timestamp of the latest message. Never the wall clock."""
    stamps = [p.ts for p in deps.store.parts() if p.ts]
    return max(stamps, key=sort_key) if stamps else ""


# ------------------------------------------------------------------ entities ----
def entity_names(entity: Entity) -> list[str]:
    return [n for n in [entity.name, *entity.aliases] if n]


def user_entity(deps: Deps) -> Entity:
    for entity in deps.store.entities():
        if entity.id == USER_ID:
            return entity
    return Entity(id=USER_ID, name=USER_ID, aliases=[], resolved=True)


def display_name(entities: dict[str, Entity], entity_id: str) -> str:
    if entity_id == USER_ID:
        return "you"
    entity = entities.get(entity_id)
    return entity.name if entity else "unknown"


def slot_of(claim: Claim) -> tuple[str, str, str]:
    return (claim.subject_id, claim.predicate, norm_text(claim.qualifier))


# ------------------------------------------------------------------ prompts and JSON ----
PROMPT_DIR = Path(__file__).resolve().parent / "prompts"


def load_prompt(name: str) -> tuple[str, PromptRef]:
    template = (PROMPT_DIR / f"{name}.txt").read_text(encoding="utf-8")
    version = hashlib.sha256(template.encode("utf-8")).hexdigest()[:12]
    return template, PromptRef(id=f"memory.{name}", version=version)


def parse_json(content: str) -> dict[str, Any] | None:
    """Best-effort reading of a model's "strict JSON" reply. None when there is no JSON object."""
    if not content:
        return None
    text = content.strip()
    start = text.find("{")
    if start < 0:
        return None
    decoder = json.JSONDecoder()
    for candidate in (text[start:], re.sub(r",\s*([}\]])", r"\1", text[start:])):
        try:
            value, _ = decoder.raw_decode(candidate)
        except ValueError:
            continue
        return value if isinstance(value, dict) else None
    return None


def as_str(value: Any) -> str:
    if value is None or isinstance(value, (dict, list, bool)):
        return ""
    return str(value).strip()


def as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []
