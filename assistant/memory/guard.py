"""The forget filter, as drawn in v3-4: "Filter: rare terms, value hash, one-valued slot key", and
"New direct user statement lifts only its own terms in its family; old details stay deleted (19)".

Tombstones hold keyed hashes only, so the filter hashes new text and compares.
model proposal, not approved: the key is the one from observability.hashing. Without MEMORY_HASH_KEY it
is new for each process, which is enough while the memory database does not outlive the process.
"""
from __future__ import annotations

from typing import Iterable

from assistant.contracts import Claim, Part, Store, Tombstone
from assistant.memory.common import PREDICATES, USER_ID, norm_text, tokens
from observability.hashing import keyed_hash

MAX_VALUE_WORDS = 8     # model proposal, not approved: a longer value is covered by its rare terms only


def words(text: str) -> list[str]:
    return tokens(text, keep_stopwords=True)


def term_hash(token: str) -> str:
    return keyed_hash(["term", token])


def value_hash(value: str) -> str:
    return keyed_hash(["value", " ".join(words(value))])


def family_hash(family: str) -> str:
    return keyed_hash(["family", " ".join(words(family))])


def slot_hash(subject: str, predicate: str, qualifier: str) -> str:
    return keyed_hash(["slot", norm_text(subject), predicate, " ".join(words(qualifier))])


def subject_name(store: Store, subject_id: str) -> str:
    """Names, not ids: a deleted entity that comes back gets a new id."""
    if subject_id == USER_ID:
        return USER_ID
    return next((e.name for e in store.entities() if e.id == subject_id), subject_id)


def _grams(text: str) -> tuple[set[str], set[str]]:
    """(term hashes, value hashes) that this text contains."""
    found = words(text)
    grams = {" ".join(found[i:i + n]) for n in range(1, MAX_VALUE_WORDS + 1)
             for i in range(len(found) - n + 1)}
    return {term_hash(t) for t in set(found)}, {keyed_hash(["value", g]) for g in grams}


class ForgetGuard:
    """Implements contracts.Guard. Reads the tombstones on every check, so a forget applies at once."""

    def __init__(self, store: Store):
        self.store = store

    def _pending_hide(self, text: str) -> bool:
        """D41: while a failed forget waits for its rerun, nothing that mentions its words goes out."""
        hide = {w for p in self.store.parts(pending=True) for w in p.data.get("_hide", [])}
        return bool(hide) and not hide.isdisjoint(tokens(text, keep_stopwords=True))

    def blocks_text(self, text: str) -> bool:
        return bool(text) and (self._pending_hide(text) or self.blocks_stored(text))

    def blocks_stored(self, text: str) -> bool:
        """Forgets only: what may not be stored."""
        stones = self.store.tombstones()
        if not stones or not text:
            return False
        terms, values = _grams(text)
        return any(terms.intersection(s.term_hashes) or values.intersection(s.value_hashes) for s in stones)

    def blocks_claim(self, claim: Claim) -> bool:
        if any(self._pending_hide(t) for t in (claim.value, claim.text, claim.span, claim.qualifier,
                                               claim.reason) if t):
            return True
        return self.blocks_stored_claim(claim)

    def blocks_stored_claim(self, claim: Claim) -> bool:
        stones = self.store.tombstones()
        if not stones:
            return False
        key = slot_hash(subject_name(self.store, claim.subject_id), claim.predicate, claim.qualifier)
        if any(key in s.slot_keys for s in stones):
            return True
        return any(self.blocks_stored(t) for t in (claim.value, claim.text, claim.span, claim.qualifier,
                                                    claim.reason) if t)

    # ------------------------------------------------------------ the lift (19) ----
    def lift(self, part: Part, *, span: str, family: str = "", subject: str = "", predicate: str = "",
             qualifier: str = "") -> bool:
        """A new fact the user states directly. Only the terms the user says again are lifted, and only
        from forgets of the same family. True when anything was lifted."""
        if part.said_by != USER_ID or part.mode != "direct" or part.channel != "chat":
            return False
        if not span or norm_text(span) not in norm_text(part.text):
            return False                        # the user must have said it
        stones = self.store.tombstones()
        if not stones:
            return False
        terms, values = _grams(span)
        name = USER_ID if norm_text(subject) in ("", "i", "me", "my", "user") else subject
        key = slot_hash(name, predicate, qualifier) if predicate in PREDICATES else ""
        mine = family_hash(family) if family else ""
        lifted = False
        for stone in stones:
            # model proposal, not approved: a forget that recorded no family can be lifted by any family
            if stone.families and mine not in stone.families:
                continue
            kept = (_without(stone.term_hashes, terms), _without(stone.value_hashes, values),
                    _without(stone.slot_keys, {key}))
            if kept != (stone.term_hashes, stone.value_hashes, stone.slot_keys):
                stone.term_hashes, stone.value_hashes, stone.slot_keys = kept
                self.store.add_tombstone(stone)  # same id: replaces the row
                lifted = True
        return lifted


def _without(items: list[str], gone: Iterable[str]) -> list[str]:
    gone = set(gone)
    return [i for i in items if i not in gone]


__all__ = ["ForgetGuard", "Tombstone", "family_hash", "slot_hash", "subject_name", "term_hash",
           "value_hash", "words"]
