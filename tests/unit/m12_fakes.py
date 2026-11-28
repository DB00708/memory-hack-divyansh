"""A small fake store, model client and recorder for the M1/M2 tests. All data is made up."""
from __future__ import annotations

import copy
import json

from assistant.contracts import AllowAll, Claim, Deps, Entity, LLMResult, Part, SearchHit, Support, Usage
from assistant.memory.common import estimate, tokens


class FakeStore:
    def __init__(self):
        self.reset()

    def reset(self):
        self._parts, self._claims, self._supports, self._entities = {}, {}, [], {}

    def add_part(self, part): self._parts[part.id] = copy.deepcopy(part)
    def get_part(self, part_id): return copy.deepcopy(self._parts.get(part_id))
    def update_part(self, part): self._parts[part.id] = copy.deepcopy(part)

    def parts(self, *, message_id=None, pending=None):
        return [copy.deepcopy(p) for p in self._parts.values()
                if (message_id is None or p.message_id == message_id)
                and (pending is None or p.pending == pending)]

    def delete_parts(self, part_ids):
        for i in list(part_ids):
            self._parts.pop(i, None)

    def add_claim(self, claim): self._claims[claim.id] = copy.deepcopy(claim)
    def get_claim(self, claim_id): return copy.deepcopy(self._claims.get(claim_id))
    def update_claim(self, claim): self._claims[claim.id] = copy.deepcopy(claim)

    def claims(self, *, subject_id=None, predicate=None, qualifier=None, family=None, statuses=None):
        return [copy.deepcopy(c) for c in self._claims.values()
                if (subject_id is None or c.subject_id == subject_id)
                and (predicate is None or c.predicate == predicate)
                and (qualifier is None or c.qualifier == qualifier)
                and (family is None or c.family == family)
                and (statuses is None or c.status in statuses)]

    def delete_claims(self, claim_ids):
        for i in list(claim_ids):
            self._claims.pop(i, None)

    def add_support(self, support): self._supports.append(support)

    def supports(self, *, claim_id=None, part_id=None, copied_from=None):
        return [s for s in self._supports
                if (claim_id is None or s.claim_id == claim_id)
                and (part_id is None or s.part_id == part_id)
                and (copied_from is None or s.copied_from == copied_from)]

    def upsert_entity(self, entity): self._entities[entity.id] = copy.deepcopy(entity)

    def entities(self, name=None):
        return [copy.deepcopy(e) for e in self._entities.values()
                if name is None or name.casefold() in [n.casefold() for n in [e.name, *e.aliases]]]

    def search(self, query, k=20, kinds=("claim", "part")):
        wanted = set(tokens(query))
        hits = []
        if "claim" in kinds:
            for c in self._claims.values():
                score = len(wanted & set(tokens(f"{c.qualifier} {c.family} {c.value} {c.text}")))
                if score:
                    hits.append(SearchHit("claim", c.id, score))
        if "part" in kinds:
            for p in self._parts.values():
                score = len(wanted & set(tokens(p.text)))
                if score:
                    hits.append(SearchHit("part", p.id, score))
        return sorted(hits, key=lambda h: -h.score)[:k]


class FakeLLM:
    """Replies come from a list. Each entry is a dict, a string, an Exception, or a function."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = []

    def chat(self, messages, *, purpose, prompt, memory_refs=(), tools=None, max_tokens=500,
             temperature=0.2, reasoning_effort="none"):
        self.calls.append({"messages": messages, "purpose": purpose, "tokens": estimate(messages),
                           "memory_refs": list(memory_refs)})
        if not self.replies:
            raise AssertionError(f"unexpected model call: {purpose}")
        reply = self.replies.pop(0)
        if callable(reply):
            reply = reply(messages[-1]["content"])
        if isinstance(reply, Exception):
            raise reply
        content = reply if isinstance(reply, str) else json.dumps(reply)
        return LLMResult(content, [], "stop", Usage(), 1, "fake")


class FakeRecorder:
    def __init__(self):
        self.changes = []

    def memory_change(self, **kwargs): self.changes.append(kwargs)


class BlockWords(AllowAll):
    def __init__(self, *words):
        self.words = [w.casefold() for w in words]

    def blocks_text(self, text):
        return any(w in text.casefold() for w in self.words)

    def blocks_claim(self, claim):
        return self.blocks_text(f"{claim.qualifier} {claim.value} {claim.text}")


def make_deps(*replies, guard=None):
    return Deps(store=FakeStore(), llm=FakeLLM(*replies), recorder=FakeRecorder(), guard=guard or AllowAll())


def seed(deps, claim_id, value, *, predicate="identifier", qualifier="", subject="user", status="current",
         text="", message_id=None, ts="2030-03-04T09:00:00+05:30", said_by="user", part_text="", **extra):
    """One fact with its root part."""
    message_id = message_id or f"msg-{claim_id}"
    part = Part(id=f"{message_id}#0", message_id=message_id, ts=ts, said_by=said_by, mode="direct",
                text=part_text or text or f"{qualifier} {value}", channel="chat")
    deps.store.add_part(part)
    claim = Claim(id=claim_id, subject_id=subject, predicate=predicate, qualifier=qualifier, value=value,
                  span=part.text, origin=extra.pop("origin", "stated"), status=status,
                  valid_from=extra.pop("valid_from", ts), observed_at=ts,
                  family=extra.pop("family", qualifier), text=text, **extra)
    deps.store.add_claim(claim)
    deps.store.add_support(Support(claim_id, part.id, "root"))
    return claim


def person(deps, entity_id, name, *aliases):
    deps.store.upsert_entity(Entity(entity_id, name, list(aliases)))
