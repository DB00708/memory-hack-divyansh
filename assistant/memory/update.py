"""Update, as drawn in v3-3: checked fact -> slot key -> which slot -> who owns it -> change type
-> version order -> change log.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import timedelta

from assistant.contracts import Claim, Deps, Part, Support
from assistant.memory.common import PREDICATES, USER_ID, norm_text, parse_ts, slot_of, sort_key, tokens
from assistant.memory.normalize import value_date

VERSION_STATUSES = ("current", "closed", "cancelled", "disputed")


@dataclass
class CheckedFact:
    subject_id: str
    predicate: str
    qualifier: str
    value: str
    span: str
    origin: str                   # stated | inferred
    change: str                   # set | cancel | exception ("same" is decided here, by value)
    valid_from: str
    reason: str = ""
    family: str = ""
    text: str = ""


# ------------------------------------------------------------------ change log ----
def _snapshot(claim: Claim) -> dict:
    return {"status": claim.status, "value": claim.value, "text": claim.text or claim.span,
            "qualifier": claim.qualifier, "valid_from": claim.valid_from,
            "valid_to": claim.valid_to, "origin": claim.origin}


def _record(deps: Deps, operation: str, claim_id: str, part: Part, before=None, after=None, reason: str = "") -> None:
    deps.recorder.memory_change(operation=operation, item_id=claim_id, source_message_id=part.message_id,
                                before=before, after=after, reason=reason)


def _new_claim(fact: CheckedFact, part: Part, status: str, **extra) -> Claim:
    values = dict(subject_id=fact.subject_id, predicate=fact.predicate, qualifier=fact.qualifier,
                  value=fact.value, span=fact.span, origin=fact.origin, status=status,
                  valid_from=fact.valid_from, observed_at=part.ts, reason=fact.reason,
                  family=fact.family, text=fact.text)
    values.update(extra)
    return Claim(id=f"c_{uuid.uuid4().hex[:12]}", **values)


def _add(deps: Deps, claim: Claim, part: Part, operation: str, reason: str = "") -> str | None:
    stored = getattr(deps.guard, "blocks_stored_claim", deps.guard.blocks_claim)
    if stored(claim):                           # the forget filter applies to new writes
        return None
    deps.store.add_claim(claim)
    deps.store.add_support(Support(claim.id, part.id, "root"))
    _record(deps, operation, claim.id, part, after=_snapshot(claim), reason=reason)
    return claim.id


def _change(deps: Deps, claim: Claim, part: Part, operation: str, why: str = "", /, **fields) -> None:
    if all(getattr(claim, k) == v for k, v in fields.items()):
        return
    before = _snapshot(claim)
    for key, value in fields.items():
        setattr(claim, key, value)
    deps.store.update_claim(claim)
    _record(deps, operation, claim.id, part, before=before, after=_snapshot(claim), reason=why)


def _support(deps: Deps, claim: Claim, part: Part) -> None:
    if not any(s.part_id == part.id for s in deps.store.supports(claim_id=claim.id)):
        deps.store.add_support(Support(claim.id, part.id, "root"))
        _record(deps, "add_support", claim.id, part)


# ------------------------------------------------------------------ which slot ----
def _live(claim: Claim) -> bool:
    return claim.status in ("current", "disputed") and not claim.one_day


def _overlaps(a: Claim, fact: CheckedFact) -> bool:
    mine, theirs = set(tokens(fact.qualifier)), set(tokens(a.qualifier))
    if mine and theirs and (mine <= theirs or theirs <= mine):
        return True
    family = set(tokens(fact.family))
    return bool(family) and family == set(tokens(a.family))


def _candidate_slots(claims: list[Claim], fact: CheckedFact) -> dict[tuple, list[Claim]]:
    slots: dict[tuple, list[Claim]] = {}
    for claim in claims:
        slots.setdefault(slot_of(claim), []).append(claim)
    exact = (fact.subject_id, fact.predicate, norm_text(fact.qualifier))
    if exact in slots and fact.qualifier:
        return {exact: slots[exact]}
    if PREDICATES[fact.predicate].many and fact.change != "cancel":
        return {exact: slots[exact]} if exact in slots else {}
    if not fact.qualifier:                      # the update names no qualifier: every such slot matches
        return slots
    return {k: v for k, v in slots.items() if any(_overlaps(c, fact) for c in v)}


def _nearest_upcoming(slots: dict[tuple, list[Claim]], now: str) -> tuple | None:
    """"Exactly one upcoming, nearest?" """
    stamp = parse_ts(now)
    dated = []
    for key, claims in slots.items():
        days = [value_date(c.value) for c in claims if _live(c)]
        days = [d for d in days if d and stamp and d >= stamp.date()]
        if days:
            dated.append((min(days), key))
    dated.sort()
    if dated and (len(dated) == 1 or dated[0][0] < dated[1][0]):
        return dated[0][1]
    return None


def _stored(deps: Deps, **filters) -> list[Claim]:
    return [c for c in deps.store.claims(statuses=list(VERSION_STATUSES), **filters) if c.origin == "stated"]


def _cancel_elsewhere(deps: Deps, fact: CheckedFact) -> dict[tuple, list[Claim]]:
    # model proposal, not approved: a cancellation that matches no slot of its own predicate may
    # name a slot filed under another predicate. Used only when exactly one slot overlaps.
    slots: dict[tuple, list[Claim]] = {}
    for claim in _stored(deps, subject_id=fact.subject_id):
        if _live(claim) and _overlaps(claim, fact):
            slots.setdefault(slot_of(claim), []).append(claim)
    return slots if len(slots) == 1 else {}


# ------------------------------------------------------------------ version order ----
def order_versions(deps: Deps, key: tuple, part: Part) -> None:
    """"Order versions by start date": each version closes where the next one starts."""
    versions = [c for c in _stored(deps, subject_id=key[0], predicate=key[1])
                if slot_of(c) == key and not c.one_day]
    versions.sort(key=lambda c: (sort_key(c.valid_from)[0], sort_key(c.observed_at)[0]))
    for index, claim in enumerate(versions):
        following = versions[index + 1] if index + 1 < len(versions) else None
        status = claim.status
        if status != "cancelled":
            status = "closed" if following else "current"
        _change(deps, claim, part, "order_versions", status=status,
                valid_to=following.valid_from if following else None)


# ------------------------------------------------------------------ the update ----
def apply_fact(deps: Deps, fact: CheckedFact, part: Part) -> str | None:
    """Apply one checked fact. Returns the id of the fact written or supported, else None."""
    if fact.origin != "stated":                 # "origin = inferred, never current"
        return _add(deps, _new_claim(fact, part, "ambiguous"), part, "add_inferred")

    info = PREDICATES[fact.predicate]
    own = _stored(deps, subject_id=fact.subject_id, predicate=fact.predicate)
    slots = _candidate_slots(own, fact)
    if fact.change == "cancel" and not slots:
        slots = _cancel_elsewhere(deps, fact)

    if len(slots) > 1:
        chosen = _nearest_upcoming(slots, part.ts)
        if chosen is None:                      # "Hold change as ambiguous, answers say so"
            held = _new_claim(fact, part, "ambiguous",
                              reason=f"change could belong to {len(slots)} different entries")
            return _add(deps, held, part, "hold_ambiguous", held.reason)
        slots = {chosen: slots[chosen]}

    if slots:
        key, claims = next(iter(slots.items()))
        fact.predicate, info = key[1], PREDICATES.get(key[1], info)
        fact.qualifier = claims[-1].qualifier
        fact.family = fact.family or claims[-1].family
    else:
        key, claims = (fact.subject_id, fact.predicate, norm_text(fact.qualifier)), []
    live = [c for c in claims if _live(c)]
    live.sort(key=lambda c: sort_key(c.valid_from)[0])
    same = [c for c in live if fact.value and norm_text(c.value) == norm_text(fact.value)]
    by_user = part.said_by == USER_ID and part.mode == "direct"

    # who owns the slot: a contact against the user's personal slot is a dispute, not a change
    if fact.subject_id == USER_ID and not info.shared and not by_user:
        if same and fact.change == "set":
            _support(deps, same[-1], part)
            return same[-1].id
        new_id = _add(deps, _new_claim(fact, part, "disputed"), part, "dispute")
        if new_id:
            for old in live:
                _change(deps, old, part, "dispute", status="disputed")
        return new_id

    if fact.change == "exception":
        day = parse_ts(fact.valid_from)
        end = (day + timedelta(days=1)).isoformat() if day else None
        return _add(deps, _new_claim(fact, part, "current", one_day=True, valid_to=end), part, "add_exception")

    if fact.change == "cancel":
        targets = same or live
        if len(targets) > 1 and info.many and not same:
            held = _new_claim(fact, part, "ambiguous",
                              reason=f"cancellation could belong to {len(targets)} different entries")
            return _add(deps, held, part, "hold_ambiguous", held.reason)
        if not targets:
            return _add(deps, _new_claim(fact, part, "cancelled"), part, "add_cancelled", fact.reason)
        target = targets[-1]
        _change(deps, target, part, "cancel", fact.reason, status="cancelled", reason=fact.reason,
                span=fact.span, observed_at=part.ts)
        _support(deps, target, part)
        order_versions(deps, slot_of(target), part)
        return target.id

    if same:                                    # same value: add support
        target = same[-1]
        _support(deps, target, part)
        if by_user and target.status == "disputed":
            # model proposal, not approved: the user restating a disputed value settles it.
            for other in live:
                if other.id != target.id:
                    _change(deps, other, part, "settle_dispute", status="closed", valid_to=part.ts)
            _change(deps, target, part, "settle_dispute", status="current")
        return target.id

    # set. The registry says whether the slot holds one value or many.
    new_id = _add(deps, _new_claim(fact, part, "current"), part, "add_alongside" if info.many else "set")
    if new_id and not info.many:
        order_versions(deps, key, part)
    # "Recalculate derived totals": no total is stored. Recall reads current facts, so totals
    # cannot go stale.  # model proposal, not approved: which totals exist is not drawn
    return new_id
