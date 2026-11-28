"""What the agent knows from memory, read through the Recall functions. No model call here."""
from __future__ import annotations

from assistant.contracts import Deps
from assistant.memory import recall
from assistant.memory.common import clip, estimate, load_prompt  # noqa: F401  (load_prompt re-used by loop)

# model proposal, not approved: which facts are always shown, and how many tokens each block may take
ALWAYS = ("standing_rule", "preference", "schedule")
RULE_SOURCES = ("standing_rule", "preference", "schedule", "travel", "appointment", "event", "health")
MEMORY_TOKENS = 1700


def _entities(deps: Deps) -> dict:
    return {e.id: e for e in deps.store.entities()}


def _lines(deps: Deps, items: list, entities: dict, limit: int) -> list[str]:
    lines: list[str] = []
    seen: set[str] = set()
    for item in items:
        if item.id in seen:
            continue
        seen.add(item.id)
        item.ref = f"M{len(lines) + 1}"
        line = recall._render(deps, item, entities)
        if deps.guard.blocks_text(line):
            continue
        if estimate([{"content": "\n".join([*lines, line])}]) > limit:
            break
        lines.append(line)
    return lines


def _items(deps: Deps, query: str, claims: list, entities: dict, now: str) -> list:
    keys = recall.map_question(query, claims, entities)
    items = recall.slot_items(deps, keys, claims, now) if keys else []
    items += recall.digest_items(deps, query, claims, now)
    items = recall.join_by_entities(items, claims, entities, now)
    for hit in deps.store.search(query, k=6, kinds=("claim", "part")):
        if hit.kind == "claim":
            claim = next((c for c in claims if c.id == hit.id), None)
            label = recall._label(claim, now) if claim else ""
            if label:
                items.append(recall.Item(claim=claim, label=label))
        else:
            part = deps.store.get_part(hit.id)
            if recall._visible_part(deps, part):
                items.append(recall.Item(part=part))
    return items


def search(deps: Deps, query: str, now: str, limit: int = 700) -> str:
    entities = _entities(deps)
    claims = recall._stated_claims(deps)
    return "\n".join(_lines(deps, _items(deps, query, claims, entities, now), entities, limit)) or "nothing found"


def context_block(deps: Deps, request: str, now: str) -> str:
    entities = _entities(deps)
    claims = recall._stated_claims(deps)
    items = []
    for claim in claims:
        label = recall._label(claim, now)
        if claim.predicate in ALWAYS and label and label != "previous":
            items.append(recall.Item(claim=claim, label=label))
    items += _items(deps, request, claims, entities, now)
    return "\n".join(_lines(deps, items, entities, MEMORY_TOKENS)) or "(no memories)"


def rule_source_lines(deps: Deps, now: str, limit: int = 2200) -> list[str]:
    """Facts that can limit a write: standing rules first, then times when the user is taken."""
    claims = recall._stated_claims(deps)
    lines: list[str] = []
    for predicate in RULE_SOURCES:
        for claim in claims:
            label = recall._label(claim, now)
            if claim.predicate != predicate or label not in ("current", "one-day"):
                continue
            line = (f"- {predicate} | about={claim.qualifier or '-'} | value={claim.value or '-'}"
                    f"{recall._weekday(claim.value)} | said on {(claim.observed_at or claim.valid_from)[:10]} | "
                    f"{clip(claim.text or claim.span, 200)}")
            if deps.guard.blocks_text(line):
                continue
            if estimate([{"content": "\n".join([*lines, line])}]) > limit:
                return lines
            lines.append(line)
    return lines
