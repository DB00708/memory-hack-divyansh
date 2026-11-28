"""Recall, as drawn in v3-4: question -> slot or open -> facts -> join -> LLM statements
-> code check -> repair from the reserve or drop -> answer + evidence.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from assistant.contracts import Claim, Deps, Entity, MemoryRef, Part
from assistant.memory.common import (PREDICATES, USER_ID, USER_WORDS, approx_tokens, as_list, as_str, clip,
                                     display_name, entity_names, estimate, has_phrase, latest_ts, load_prompt,
                                     norm_text, parse_json, parse_ts, slot_of, sort_key, tokens)
from assistant.memory.normalize import WEEKDAYS, find_date, value_date

DONT_KNOW = "I don't know."

FIRST_CALL_TOKENS = 3400           # "LLM: statements, 3,400 tokens"
REPAIR_TOKENS = 600                # "Repair from 600 reserved"
MAX_ANSWER_OUTPUT = 700

# model proposal, not approved: every number below. The diagram names the signals, not the weights.
SIGNAL_WEIGHTS = {"due_soon": 4.0, "open_item": 3.0, "commitment": 2.0, "recent_change": 1.5}
DIGEST_THRESHOLD = 1.0             # "All above threshold": at least one signal
DUE_SOON_DAYS = 7
RECENT_CHANGE_DAYS = 3
MAX_SLOTS = 6                      # more matching slots than this means the question is open
MAX_JOINED = 12
MAX_TEXT_PARTS = 6
# model proposal, not approved: open item 8. As drawn, the open path has no keyword or meaning
# search. Set MEMENTO_OPEN_PATH_SEARCH=1 to measure the difference.
OPEN_PATH_SEARCH = os.environ.get("MEMENTO_OPEN_PATH_SEARCH") == "1"

LIVE_STATUSES = ("current", "closed", "cancelled", "disputed", "ambiguous")
COMMITMENTS = ("appointment", "event", "deadline", "travel")
OPEN_ITEMS = ("task", "request")


@dataclass
class Item:
    """One line shown to the model: a fact, or a piece of saved text."""
    claim: Claim | None = None
    part: Part | None = None
    label: str = ""                # current | previous | cancelled | disputed | unconfirmed | one-day
    score: float = 0.0
    on_slot: bool = False
    ref: str = ""                  # F1, T1
    line: str = ""

    @property
    def id(self) -> str:
        return self.claim.id if self.claim else self.part.id


# ------------------------------------------------------------------ visibility ----
def _stated_claims(deps: Deps) -> list[Claim]:
    """Facts an answer may use: stated, not quarantined, not blocked by the forget filter."""
    return [c for c in deps.store.claims(statuses=list(LIVE_STATUSES))
            if c.origin == "stated" and not deps.guard.blocks_claim(c)]


def _visible_part(deps: Deps, part: Part | None) -> bool:
    return part is not None and not deps.guard.blocks_text(part.text)


def _label(claim: Claim, now: str) -> str:
    """How the fact stands at as_of. Empty means it must not be shown."""
    if claim.status == "cancelled":
        return "cancelled"
    if claim.status == "disputed":
        return "disputed"
    if claim.status == "ambiguous":
        return "unconfirmed"
    day = parse_ts(now)
    if claim.one_day:
        return "one-day"
    if claim.status == "closed":
        if claim.valid_to and day and sort_key(claim.valid_to) > sort_key(now):
            return "current"          # replaced only from a later start date
        return "previous"
    if day and claim.valid_from and sort_key(claim.valid_from)[0] > sort_key(now)[0]:
        starts = value_date(claim.valid_from)
        if starts and starts > day.date():
            return f"starts {starts.isoformat()}"
    return "current"


# ------------------------------------------------------------------ question -> slot ----
def mentioned_entities(question: str, entities: dict[str, Entity]) -> set[str]:
    found = set()
    low = norm_text(question).replace("'s", "")
    for entity in entities.values():
        if entity.id == USER_ID:
            continue
        for name in entity_names(entity):
            if norm_text(name) not in USER_WORDS and has_phrase(low, name):
                found.add(entity.id)
    return found


def claim_links(claim: Claim, entities: dict[str, Entity]) -> set[str]:
    """Entity ids a fact is linked to: its subject, and every entity it names."""
    links = set() if claim.subject_id == USER_ID else {claim.subject_id}
    blob = " ".join([claim.qualifier, claim.value, claim.text]).replace("'s", "")
    for entity in entities.values():
        if entity.id != USER_ID and any(has_phrase(blob, n) for n in entity_names(entity)
                                        if norm_text(n) not in USER_WORDS):
            links.add(entity.id)
    return links


def map_question(question: str, claims: list[Claim], entities: dict[str, Entity]) -> list[tuple[str, str, str]]:
    """Code maps the question by alias + entity to slot keys. An empty list means "open"."""
    asked = set(tokens(question))
    asked_all = set(tokens(question, keep_stopwords=True))
    named = mentioned_entities(question, entities)
    named_words = {w for i in named for n in entity_names(entities[i]) for w in tokens(n)}
    scores: dict[tuple[str, str, str], float] = {}
    for claim in claims:
        info = PREDICATES.get(claim.predicate)
        # the topic name (family) counts only when the whole of it is asked: one common word of
        # it, such as "work" in a two-word topic, does not point at the slot
        family = set(tokens(claim.family))
        alias_hits = (set(tokens(claim.qualifier)) & asked) | (family if family and family <= asked else set())
        own_hits = alias_hits - named_words
        predicate_hit = bool(info) and any(t in asked_all for a in info.aliases for t in tokens(a, keep_stopwords=True))
        if not alias_hits and not predicate_hit:
            continue
        links = claim_links(claim, entities)
        # the whole of a name of two or more words is the slot's own name: it counts in full
        qualifier = set(tokens(claim.qualifier))
        if not own_hits and len(qualifier) > 1 and qualifier <= asked:
            own_hits = qualifier
        # a slot with no link to a named entity still matches on its own words: a "named
        # entity" may be an ordinary thing that only qualifies the question
        if named and not (named & links) and not own_hits:
            continue
        score = 2.0 * len(own_hits) + (1.0 if predicate_hit else 0.0) + (1.0 if named & links else 0.0)
        key = slot_of(claim)
        scores[key] = max(score, scores.get(key, 0.0))
    if not scores:
        return []
    best = max(scores.values())
    keys = [k for k, v in scores.items() if v == best]
    return keys if len(keys) <= MAX_SLOTS else []


# ------------------------------------------------------------------ slot path ----
def claim_subject_predicate(claim: Claim) -> tuple[str, str]:
    return (claim.subject_id, claim.predicate)


def slot_items(deps: Deps, keys: list[tuple[str, str, str]], claims: list[Claim], now: str) -> list[Item]:
    """"Search that slot at as_of, filtered": the slot's facts, then saved text on the same slot."""
    items = []
    families = {key[:2] for key in keys}
    for claim in claims:
        # a held (ambiguous) change names no single slot, so it shows on every slot it could mean
        held = claim.status == "ambiguous" and claim.reason and claim_subject_predicate(claim) in families
        if slot_of(claim) in keys or held:
            label = _label(claim, now)
            if label:
                items.append(Item(claim=claim, label=label, on_slot=True))
    # user first, then current before older values, newest first
    items.sort(key=lambda i: sort_key(i.claim.observed_at or i.claim.valid_from)[0], reverse=True)
    items.sort(key=lambda i: (i.label == "previous", not _said_by_user(deps, i.claim)))

    words = {w for key in keys for w in tokens(key[2])}
    words |= {w for i in items for w in tokens(i.claim.family)}
    if not words:
        return items
    supporting = {s.part_id for i in items for s in deps.store.supports(claim_id=i.claim.id)}
    texts = []
    for hit in deps.store.search(" ".join(sorted(words)), k=20, kinds=("part",)):
        part = deps.store.get_part(hit.id)
        if part and part.id not in supporting and _visible_part(deps, part) and words & set(tokens(part.text)):
            texts.append(part)
    # model proposal, not approved: open item 4/16. Newest saved text first, so a later change
    # that never became a fact is still seen on the slot.
    texts.sort(key=lambda p: sort_key(p.ts)[0], reverse=True)
    items.extend(Item(part=p, on_slot=True) for p in texts[:MAX_TEXT_PARTS])
    return items


def _said_by_user(deps: Deps, claim: Claim) -> bool:
    for support in deps.store.supports(claim_id=claim.id):
        part = deps.store.get_part(support.part_id)
        if support.kind == "root" and part and part.said_by == USER_ID:
            return True
    return False


# ------------------------------------------------------------------ open path: digest ----
def time_window(question: str, now: str) -> tuple[date, date] | None:
    # model proposal, not approved: window reading. "this week" is today and the next 7 days.
    stamp = parse_ts(now)
    if stamp is None:
        return None
    today, low = stamp.date(), norm_text(question)
    if "today" in low or "tonight" in low:
        return today, today
    if "tomorrow" in low:
        return today + timedelta(days=1), today + timedelta(days=1)
    if "next week" in low:
        start = today + timedelta(days=7 - today.weekday())
        return start, start + timedelta(days=6)
    if "weekend" in low:
        start = today + timedelta(days=(5 - today.weekday()) % 7)
        return start, start + timedelta(days=1)
    if "week" in low:
        return today, today + timedelta(days=7)
    if any(name in low.split() or f"{name}?" in low.split() for name in WEEKDAYS if len(name) > 5):
        day = find_date(question, now)
        return (day, day) if day else None
    return None


def digest_items(deps: Deps, question: str, claims: list[Claim], now: str) -> list[Item]:
    """Facts in the time window, ranked: due soon, open item, commitment, recent change."""
    stamp = parse_ts(now)
    today = stamp.date() if stamp else None
    window = time_window(question, now)
    previous = {slot_of(c) for c in claims if c.status == "closed"}
    items = []
    for claim in claims:
        label = _label(claim, now)
        if not label or label == "previous":
            continue
        due = value_date(claim.value)
        seen = parse_ts(claim.observed_at or claim.valid_from)
        recent = bool(today and seen and 0 <= (today - seen.date()).days <= RECENT_CHANGE_DAYS
                      and (label != "current" or slot_of(claim) in previous))
        if window and due and not (window[0] <= due <= window[1]) and not recent:
            continue
        signals = []
        past = bool(due and today and due < today)
        if due and today and 0 <= (due - today).days <= DUE_SOON_DAYS:
            signals.append("due_soon")
        if claim.predicate in OPEN_ITEMS and label != "cancelled" and not past:
            signals.append("open_item")
        if claim.predicate in COMMITMENTS and not past:
            signals.append("commitment")
        if recent:
            signals.append("recent_change")
        score = sum(SIGNAL_WEIGHTS[s] for s in signals)
        if score >= DIGEST_THRESHOLD:
            items.append(Item(claim=claim, label=label, score=score))
    items.sort(key=lambda i: sort_key(i.claim.observed_at or i.claim.valid_from)[0], reverse=True)
    items.sort(key=lambda i: -i.score)
    if OPEN_PATH_SEARCH:
        for hit in deps.store.search(question, k=8, kinds=("part",)):
            part = deps.store.get_part(hit.id)
            if _visible_part(deps, part):
                items.append(Item(part=part))
    return items


# ------------------------------------------------------------------ join ----
def join_by_entities(items: list[Item], claims: list[Claim], entities: dict[str, Entity], now: str,
                     hops: int = 2) -> list[Item]:
    """"Join by entity links, up to 2 hops". The user is not a link, or everything would join."""
    chosen = {i.claim.id for i in items if i.claim}
    links = {c.id: claim_links(c, entities) for c in claims}
    frontier: set[str] = set()
    for item in items:
        if item.claim:
            frontier |= links.get(item.claim.id, set())
    seen: set[str] = set()
    added: list[Item] = []
    for _ in range(hops):
        frontier -= seen
        if not frontier:
            break
        seen |= frontier
        following: set[str] = set()
        for claim in claims:
            if claim.id in chosen or not (links[claim.id] & frontier):
                continue
            label = _label(claim, now)
            if not label or label == "previous" or len(added) >= MAX_JOINED:
                continue
            chosen.add(claim.id)
            added.append(Item(claim=claim, label=label))
            following |= links[claim.id]
        frontier = following
    return items + added


# ------------------------------------------------------------------ lines and budget ----
def _weekday(value: str) -> str:
    day = value_date(value)
    return f" ({day.strftime('%A')} {day.day} {day.strftime('%b')})" if day else ""


def _render(deps: Deps, item: Item, entities: dict[str, Entity]) -> str:
    if item.part:
        p = item.part
        return (f"[{item.ref}] saved text, said_by={p.said_by}{', quoted' if p.mode == 'quoted' else ''}, "
                f"on {p.ts[:16]}: {clip(' '.join(p.text.split()), 260)}")
    c = item.claim
    roots = [deps.store.get_part(s.part_id) for s in deps.store.supports(claim_id=c.id) if s.kind == "root"]
    speakers = sorted({p.said_by for p in roots if p})
    line = (f"[{item.ref}] subject={display_name(entities, c.subject_id)} | predicate={c.predicate} | "
            f"about={c.qualifier or '-'} | value={c.value or '-'}{_weekday(c.value)} | status={item.label}")
    if c.reason:
        line += f" | reason={clip(c.reason, 80)}"
    if speakers:
        line += f" | said_by={','.join(speakers)}"
    line += f" | on {(c.observed_at or c.valid_from)[:10]} | {clip(c.text or c.span, 160)}"
    return line


def _header(question: str, now: str) -> str:
    stamp = parse_ts(now)
    when = f"{now[:16]} ({stamp.strftime('%A')})" if stamp else "unknown"
    return f"Now: {when}\nQuestion: {question}\nMemory lines:\n"


def fit_lines(deps: Deps, system: str, question: str, now: str, items: list[Item],
              entities: dict[str, Entity], limit: int) -> tuple[list[dict[str, str]], list[Item]]:
    """Keep lines in rank order while the whole prompt stays inside the limit."""
    kept: list[Item] = []
    body = _header(question, now)
    facts = texts = 0
    for item in items:
        if item.claim:
            facts, item.ref = facts + 1, f"F{facts + 1}"
        else:
            texts, item.ref = texts + 1, f"T{texts + 1}"
        item.line = _render(deps, item, entities)
        candidate = body + item.line + "\n"
        if estimate([{"content": system}, {"content": candidate}]) > limit:
            break
        body = candidate
        kept.append(item)
    return [{"role": "system", "content": system}, {"role": "user", "content": body}], kept


# ------------------------------------------------------------------ the code check ----
def _same(a: str, b: str) -> bool:
    return norm_text(a).strip(" .\"'") == norm_text(b).strip(" .\"'")


def _subject_matches(said: str, claim: Claim, entities: dict[str, Entity]) -> bool:
    if norm_text(said) in USER_WORDS:
        return claim.subject_id == USER_ID
    entity = entities.get(claim.subject_id)
    if claim.subject_id == USER_ID or entity is None:
        return False
    return any(_same(said, n) for n in entity_names(entity))


def _text_names_subject(text: str, claim: Claim, entities: dict[str, Entity]) -> bool:
    """The sentence itself must name a subject who is not the user. Without this, a sentence can
    declare the right subject and still tell the user the fact is theirs."""
    if claim.subject_id == USER_ID:
        return True
    entity = entities.get(claim.subject_id)
    if entity is None:
        return False
    names = set()
    for name in entity_names(entity):
        bare = name.lstrip("@")
        names |= {name, bare, bare.split()[0] if bare.split() else bare}
    return any(len(n) > 1 and has_phrase(text.replace("'s", ""), n) for n in names)


def check_statement(statement: dict[str, Any], by_ref: dict[str, Item],
                    entities: dict[str, Entity]) -> Item | None:
    """Code compares subject id, predicate and value with the cited fact."""
    item = by_ref.get(as_str(statement.get("fact")).strip("[]"))
    if item is None or not as_str(statement.get("text")):
        return None
    value = as_str(statement.get("value"))
    if item.part:
        return item if value and norm_text(value) in norm_text(item.part.text) else None
    claim = item.claim
    if not _subject_matches(as_str(statement.get("subject")), claim, entities):
        return None
    if not _text_names_subject(as_str(statement.get("text")), claim, entities):
        return None
    if not _same(as_str(statement.get("predicate")), claim.predicate):
        return None
    value = value.split(" (")[0] if value_date(value) else value
    if not _same(value, claim.value or "-") and not (not claim.value and not value):
        return None
    return item


def _call(deps: Deps, messages: list[dict[str, str]], purpose: str, prompt, items: list[Item]) -> dict | None:
    refs = [MemoryRef(i.id, approx_tokens(i.line)) for i in items]
    try:
        result = deps.llm.chat(messages, purpose=purpose, prompt=prompt, memory_refs=refs,
                               max_tokens=MAX_ANSWER_OUTPUT, temperature=0.0)
    except Exception:  # a failed call is the drawn "fail" path, whatever the cause
        return None
    return parse_json(result.content)


def _verify(deps: Deps, reply: dict | None, items: list[Item], entities: dict[str, Entity]
            ) -> tuple[list[tuple[str, Item]], list[dict], list[Item]]:
    by_ref = {i.ref: i for i in items}
    good, bad, bad_items = [], [], []
    for statement in as_list((reply or {}).get("statements")):
        if not isinstance(statement, dict):
            continue
        text = as_str(statement.get("text"))
        item = check_statement(statement, by_ref, entities)
        if item is None:
            bad.append(statement)
            cited = by_ref.get(as_str(statement.get("fact")).strip("[]"))
            if cited:
                bad_items.append(cited)
        elif not deps.guard.blocks_text(text):
            good.append((text, item))
    return good, bad, bad_items


# ------------------------------------------------------------------ output ----
def _evidence(deps: Deps, cited: list[Item]) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in cited:
        if item.part:
            parts = [item.part]
        else:
            supports = sorted(deps.store.supports(claim_id=item.claim.id), key=lambda s: s.kind != "root")
            parts = [deps.store.get_part(s.part_id) for s in supports if s.kind == "root"]
            parts = sorted((p for p in parts if p), key=lambda p: sort_key(p.ts)[0], reverse=True)[:2]
        for part in parts:
            if part and part.id not in seen and _visible_part(deps, part):
                seen.add(part.id)
                out.append({"message_id": part.message_id, "text": clip(part.text, 400)})
    return out[:8]


def _unknown() -> dict[str, Any]:
    return {"answer": DONT_KNOW, "evidence": []}


def _template(deps: Deps, items: list[Item], keys: list[tuple[str, str, str]],
              entities: dict[str, Entity]) -> dict[str, Any]:
    """Both calls failed: a template, only if the top fact matches the slot key; else "I don't know"."""
    top = items[0] if items else None
    if not keys or top is None or top.claim is None or slot_of(top.claim) not in keys:
        return _unknown()
    claim = top.claim
    if top.label == "previous":
        return _unknown()
    text = claim.text or f"{display_name(entities, claim.subject_id)}: {claim.predicate} {claim.qualifier}".strip()
    if claim.value and norm_text(claim.value) not in norm_text(text):
        text = f"{text.rstrip('.')}: {claim.value}{_weekday(claim.value)}"
    if top.label != "current":
        text = f"{text.rstrip('.')} ({top.label}{': ' + claim.reason if claim.reason else ''})"
    if deps.guard.blocks_text(text):
        return _unknown()
    return {"answer": text, "evidence": _evidence(deps, [top])}


def answer(deps: Deps, question: str) -> dict[str, Any]:
    """Return {"answer": str, "evidence": [{"message_id", "text"}]}. At most 2 calls, 4,000 tokens."""
    now = latest_ts(deps)
    if not question.strip() or not now:
        return _unknown()
    entities = {e.id: e for e in deps.store.entities()}
    claims = _stated_claims(deps)

    keys = map_question(question, claims, entities)
    if keys:
        items = slot_items(deps, keys, claims, now)
        if not items:                       # no stated fact or part on that slot
            return _unknown()
    else:
        items = digest_items(deps, question, claims, now)
    items = join_by_entities(items, claims, entities, now)
    if not items:
        return _unknown()

    system, prompt = load_prompt("answer")
    messages, shown = fit_lines(deps, system, question, now, items, entities, FIRST_CALL_TOKENS)
    if not shown:                           # even one line does not fit (very long question)
        return _unknown()
    reply = _call(deps, messages, "answer", prompt, shown)
    if reply is not None and reply.get("unknown") is True:
        return _unknown()
    good, bad, bad_items = _verify(deps, reply, shown, entities)

    if bad or reply is None:                # "Repair from 600 reserved, or drop"
        repair_system, repair_prompt = load_prompt("repair")
        candidates = bad_items or shown
        unique = list({i.id: i for i in candidates}.values())
        repair_question = question
        if bad:
            wrong = " / ".join(clip(as_str(s.get("text")), 120) for s in bad[:3])
            repair_question = f"{question}\nStatements that failed the check: {wrong}"
        copies = [Item(claim=i.claim, part=i.part, label=i.label) for i in unique]
        messages, repaired = fit_lines(deps, repair_system, repair_question, now, copies, entities, REPAIR_TOKENS)
        if repaired:
            fixed, _, _ = _verify(deps, _call(deps, messages, "answer_repair", repair_prompt, repaired),
                                  repaired, entities)
            have = {item.id for _, item in good}
            good += [(text, item) for text, item in fixed if item.id not in have]

    if not good:
        return _template(deps, shown, keys, entities)
    text = " ".join(t if t.endswith((".", "!", "?")) else f"{t}." for t, _ in good)
    if deps.guard.blocks_text(text):
        return _unknown()
    return {"answer": text, "evidence": _evidence(deps, [item for _, item in good])}
