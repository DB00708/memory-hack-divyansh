"""Forget, as drawn in the v3-4 Forget panel:
rule or model labels -> target words -> delete every part stating it -> queue until stable ->
delete everywhere -> leak scan (3 passes) -> quarantine -> filter (tombstone of keyed hashes).

No model is called here. Only a user + direct chat part can forget.
Not built: "retried every minute" for quarantined rows (model proposal, not approved: quarantine retry;
a retry needs the readable words, which must not be kept).
"""
from __future__ import annotations

import json
import re
import uuid
from typing import Iterable

from assistant import context
from assistant.contracts import Claim, Deps, Entity, ForgetOp, Part, Tombstone
from assistant.memory.common import (PREDICATES, STOPWORDS, USER_ID, USER_WORDS, entity_names, has_phrase,
                                     norm_text, slot_of, sort_key, user_entity)
from assistant.memory.guard import (MAX_VALUE_WORDS, family_hash, slot_hash, subject_name, term_hash,
                                    value_hash, words)
from assistant.memory.normalize import mentions_value

SCAN_PASSES = 3


def _may_forget(part: Part) -> bool:
    return part.said_by == USER_ID and part.mode == "direct" and part.channel == "chat"


# ------------------------------------------------------------------ the rule (13) ----
# model proposal, not approved: open item 13, the command forms. The whole part must be the one command:
# anything else, "don't forget ..." and "forget to ..." included, goes to call 1.
_COMMAND = re.compile(
    r"^(?:(?:hey|ok|okay|actually|also|note|ps|reminder)[,:]? )?(?:(?:please|pls)[,:]? )?"
    r"(?:(?:can|could|will|would) you )?(?:(?:please|pls)[,:]? )?"
    r"(?:forget|delete|erase|wipe)(?: (?!to\b))"
    r"(?:(?:what|everything|all|anything)(?: that)?(?: (?:i|i've)(?: have)? (?:told|said to) you)? about |about )?"
    r"(?P<target>[^.!?;:,\n]+?)(?:,? please)?\s*[.!?]*$")
_DETERMINER = re.compile(r"^(?:(?:about|the|my|our|that|this|a|an)\s+)+")
_POSSESSIVE = re.compile(r"^(?P<who>[\w@.\-]+(?: [\w.\-]+)?)'s\s+(?P<thing>.+)$")
# model proposal, not approved: which target words are "change words" (15)
_CHANGE_WORDS = frozenset("move change update reschedule rescheduling shift switch".split())


def _core(target: str) -> str:
    """The thing named. Call 1 may copy the whole request as the target words, so when a sentence of it
    is a forget command, only what that command names is kept."""
    text = norm_text(target)
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        match = _COMMAND.match(sentence)
        if match:
            text = match["target"]
            break
    return _DETERMINER.sub("", text.strip()).strip(" .!?\"'")


def _named_entities(deps: Deps, name: str) -> list[Entity]:
    wanted = norm_text(name)
    return [e for e in deps.store.entities()
            if e.id != USER_ID and wanted in [norm_text(n) for n in entity_names(e)]]


def _claim_words(claim: Claim) -> str:
    return " \n ".join(v for v in (claim.text, claim.span, claim.value, claim.qualifier.replace("_", " "),
                                   claim.reason, claim.family) if v)


def _about(claim: Claim, entity: Entity) -> bool:
    """"Its facts": the entity is the subject, or the fact names it."""
    return claim.subject_id == entity.id or any(has_phrase(_claim_words(claim), n) for n in entity_names(entity))


def rule_match(deps: Deps, part: Part) -> ForgetOp | None:
    """"Target equals one alias in one family, no standing rule among candidates?" Code only."""
    if not _may_forget(part):
        return None
    match = _COMMAND.match(norm_text(part.text))
    if not match:
        return None
    target = match["target"].strip()
    alias = _core(target)
    if not alias or alias in USER_WORDS or all(w in STOPWORDS for w in alias.split()):
        return None
    claims = deps.store.claims()
    # model proposal, not approved: an "alias" is a family name, a slot qualifier, or an entity name
    candidates = {c.id: c for c in claims
                  if alias in (norm_text(c.family), norm_text(c.qualifier.replace("_", " ")))}
    named = _named_entities(deps, alias)
    if len(named) > 1:
        return None
    for entity in named:
        candidates.update({c.id: c for c in claims if _about(c, entity)})
    families = {norm_text(c.family) for c in candidates.values()}
    if len(families) != 1 or "" in families:
        return None
    family = families.pop()
    pool = [*candidates.values(), *(c for c in claims if norm_text(c.family) == family and alias == family)]
    if any(c.predicate == "standing_rule" for c in pool):
        return None
    context.ids_only()
    return ForgetOp(part_id=part.id, target_words=target, kind="fact", family=family,
                    entities=[e.name for e in named],
                    claim_ids=sorted({c.id for c in pool}), used_model=False)


def fallback_match(deps: Deps, part: Part) -> ForgetOp | None:
    """The command rule matched but did not settle the target, and the model call failed. The forget
    still runs, from the command's own words: the facts that hold every word of the thing named."""
    if not _may_forget(part):
        return None
    match = _COMMAND.match(norm_text(part.text))
    if not match:
        return None
    target = match["target"].strip()
    wanted = {w for w in words(_core(target)) if w not in STOPWORDS and w not in _CHANGE_WORDS}
    if not wanted or _core(target) in USER_WORDS:
        return None
    context.ids_only()
    ids = sorted(c.id for c in deps.store.claims()
                 if c.predicate != "standing_rule" and wanted <= set(words(_claim_words(c))))
    return ForgetOp(part_id=part.id, target_words=target, kind="fact", claim_ids=ids, used_model=False)


# ------------------------------------------------------------------ target words (14, 15, 22) ----
def _target_kind(deps: Deps, op: ForgetOp) -> tuple[str, list[Entity]]:
    core = _core(op.target_words)
    possessive = _POSSESSIVE.match(core)
    if possessive and possessive["who"] not in USER_WORDS:
        return "possessive", _named_entities(deps, possessive["who"])
    named = _named_entities(deps, core)
    if named:
        return "entity", named
    if _CHANGE_WORDS.intersection(words(core)):
        return "change", []
    return "thing", []


def _select(deps: Deps, op: ForgetOp, kind: str, entities: list[Entity]) -> list[Claim]:
    claims = deps.store.claims()
    by_id = {c.id: c for c in claims}
    chosen = {i: by_id[i] for i in op.claim_ids if i in by_id}
    family = norm_text(op.family)

    if kind == "entity":                        # "its facts; standing rules kept"
        for entity in entities:
            chosen.update({c.id: c for c in claims if _about(c, entity)})
        return [c for c in chosen.values() if c.predicate != "standing_rule"]

    if kind == "possessive":                    # "family + subject, never whole entity"
        core = _core(op.target_words)
        match = _POSSESSIVE.match(core)
        thing = set(words(match["thing"]))
        def theirs(c: Claim) -> bool:
            return any(_about(c, e) for e in entities) or has_phrase(_claim_words(c), match["who"])
        def same_thing(c: Claim) -> bool:
            return (bool(family) and norm_text(c.family) == family) or thing <= set(words(_claim_words(c)))
        # model proposal, not approved: when call 1 labelled nothing, code selects by family or thing words
        if not chosen:
            chosen = {c.id: c for c in claims if same_thing(c)}
        chosen = {i: c for i, c in chosen.items() if theirs(c)}
    elif not chosen and family:
        # model proposal, not approved: with no "in" label, take the family, narrowed by the named entities
        named = [e for name in op.entities for e in _named_entities(deps, name)]
        chosen = {c.id: c for c in claims if norm_text(c.family) == family
                  and (not op.entities or any(_about(c, e) for e in named))}

    # every version of each chosen slot. model proposal, not approved: a slot with no qualifier can
    # hold unrelated facts, so it is not widened.
    slots = {slot_of(c) for c in chosen.values() if c.qualifier}
    if kind == "change":                        # "newer version only, older stays closed"
        newest: dict[tuple, Claim] = {}
        for claim in sorted(claims, key=lambda c: (sort_key(c.valid_from)[0], sort_key(c.observed_at)[0])):
            if slot_of(claim) in slots:
                newest[slot_of(claim)] = claim
        loose = [c for c in chosen.values() if slot_of(c) not in slots]
        return [*newest.values(), *loose]
    chosen.update({c.id: c for c in claims if slot_of(c) in slots})
    return list(chosen.values())


# ------------------------------------------------------------------ what to look for ----
# model proposal, not approved: open item 18, "noun, name, number or date". There is no word-class
# tagger, so these frequent non-nouns are left out and every other word counts.
_NOT_NOUNS = frozenset("""user want wants wanted say says said told take takes took make makes made give gave
set move moves moved change changes changed cancel cancels cancelled start starts started meet meets send sent
call calls called like likes prefer prefers plan plans got has have will just also now then new old very more
into over under after before until every each some other per one two first last due off out back keep kept
forget delete erase wipe everything anything something nothing thing things stuff
actually really please anywhere don not still currently between among them they their our ours she his her
its who what which about around through during without within look looks looking ask asks asked asking
tell tells telling saying hold""".split())


def _text_of(part: Part) -> str:
    values = [part.text, part.said_by]
    values += [str(v) for k, v in part.data.items() if k != "ts" and not k.startswith("_")]
    return " \n ".join(values)


def _rare(term: str, kept_claims: list[Claim], kept_parts: list[Part]) -> bool:
    """"Rare = noun, name, number or date in 0 kept facts and at most 2 kept parts" (18)."""
    if any(term in words(_claim_words(c)) for c in kept_claims):
        return False
    return sum(term in words(p.text) for p in kept_parts) <= 2


def _protected_terms(deps: Deps, kind: str, entities: list[Entity]) -> set[str]:
    names = [*entity_names(user_entity(deps)), USER_ID]
    if kind == "possessive":                    # never the whole entity
        names += [n for e in entities for n in entity_names(e)]
    return {w for n in names for w in words(n)}


def _rare_terms(texts: Iterable[str], protected: set[str], claims: list[Claim], parts: list[Part]) -> list[str]:
    found = {w for t in texts for w in words(t)}
    return sorted(w for w in found
                  if len(w) >= 3 and w not in STOPWORDS and w not in _NOT_NOUNS and w not in protected
                  and _rare(w, claims, parts))


def _needles(phrases: Iterable[str], protected: set[str], kept_claims: list[Claim],
             kept_parts: list[Part]) -> list[str]:
    """Whole phrases the leak scan looks for. A phrase that a kept fact states is not a leak.
    model proposal, not approved: under 4 characters is skipped, and a single word must be rare."""
    out: dict[str, None] = {}
    for phrase in phrases:
        phrase = norm_text(phrase).strip(" .!?,\"'")
        tokens_ = words(phrase)
        if len(phrase) < 4 or not tokens_ or all(t in STOPWORDS or t in _NOT_NOUNS or t in protected
                                                 for t in tokens_):
            continue
        if any(has_phrase(_claim_words(c), phrase) for c in kept_claims):
            continue
        if len(tokens_) == 1 and not _rare(tokens_[0], kept_claims, kept_parts):
            continue
        out[phrase] = None
    return list(out)


# ------------------------------------------------------------------ delete ----
def _log(deps: Deps, operation: str, item_id: str, source: Part) -> None:
    deps.recorder.memory_change(operation=operation, item_id=item_id, source_message_id=source.message_id,
                                before=None, after=None, reason="")


def _delete_claims(deps: Deps, ids: set[str], source: Part, gone: set[str]) -> None:
    ids = {i for i in ids if deps.store.get_claim(i)}
    deps.store.delete_claims(ids)
    for claim_id in ids:
        _log(deps, "forget_claim", claim_id, source)
    gone.update(ids)


def _delete_parts(deps: Deps, ids: set[str], source: Part, gone_parts: set[str], gone_claims: set[str]) -> None:
    """"Queue until stable: roots, children, links": a deleted part takes its copies, and every fact
    that no other root supports."""
    queue = set(ids)
    while queue:
        part_id = queue.pop()
        if part_id in gone_parts:
            continue
        links = deps.store.supports(part_id=part_id)      # read first: deleting the part drops them
        deps.store.delete_parts([part_id])
        gone_parts.add(part_id)
        _log(deps, "forget_part", part_id, source)
        orphans = set()
        for link in links:
            if link.kind == "root" and not any(s.kind == "root"
                                               for s in deps.store.supports(claim_id=link.claim_id)):
                orphans.add(link.claim_id)
        for claim_id in orphans:
            queue.update(s.part_id for s in deps.store.supports(claim_id=claim_id))
            _delete_claims(deps, {claim_id}, source, gone_claims)


def _rule_parts(deps: Deps) -> set[str]:
    """Parts behind a kept standing rule stay (22)."""
    return {s.part_id for c in deps.store.claims() if c.predicate == "standing_rule"
            for s in deps.store.supports(claim_id=c.id)}


def _leaks(deps: Deps, needles: list[str], skip_parts: set[str]) -> list[tuple[str, str]]:
    """The store's scan is a substring match: keep only the hits that hold a needle as whole words."""
    def hit(text: str) -> bool:
        return any(has_phrase(text, n) for n in needles)

    found: dict[tuple[str, str], None] = {}
    for table, row in deps.store.scan_text(needles):
        if table in ("search_fts", "vectors"):
            kind, ref = row.split(":", 1)
            table, row = f"{kind}s", ref
        if table == "parts":
            part = deps.store.get_part(row)
            if part and row not in skip_parts and hit(_text_of(part)):
                found[(table, row)] = None
        elif table == "claims":
            claim = deps.store.get_claim(row)
            if claim and claim.status != "quarantined" and hit(_claim_words(claim)):
                found[(table, row)] = None
        elif table == "entities":
            if row != USER_ID and any(e.id == row and hit(" \n ".join(entity_names(e)))
                                      for e in deps.store.entities()):
                found[(table, row)] = None
        elif table == "actions":
            if any(hit(json.dumps(a, ensure_ascii=False, default=str)) for a in deps.store.actions()):
                found[(table, row)] = None
        # supports hold ids, and tombstones hold hashes
    return list(found)


def _drop_entities(deps: Deps, candidates: list[Entity]) -> int:
    """Delete an entity that nothing kept refers to."""
    delete = getattr(deps.store, "delete_entities", None)
    if delete is None or not candidates:
        return 0
    claims, parts = deps.store.claims(), deps.store.parts()
    doomed = [e.id for e in candidates
              if not any(_about(c, e) for c in claims)
              and not any(has_phrase(_text_of(p), n) for p in parts for n in entity_names(e))]
    delete(doomed)
    return len(doomed)


# ------------------------------------------------------------------ the forget ----
def apply(deps: Deps, op: ForgetOp) -> dict:
    """Run one forget. Returns ids-free counts. 0 model calls."""
    context.ids_only()                          # "the forget call's own trace never stores text"
    request = deps.store.get_part(op.part_id)
    if request is None or not _may_forget(request):
        return {"applied": False}

    kind, entities = _target_kind(deps, op)
    selected = _select(deps, op, kind, entities)
    if kind == "entity":
        selected = [c for c in selected if c.predicate != "standing_rule"]
    selected_ids = {c.id for c in selected}
    protected = _protected_terms(deps, kind, entities)
    all_entities = deps.store.entities()
    subjects = {c.id: subject_name(deps.store, c.subject_id) for c in selected}

    # "Delete every part stating it, any sender, assistant copies included (16)"
    parts = deps.store.parts()
    linked = {s.part_id for i in selected_ids for s in deps.store.supports(claim_id=i)}
    stated = set(linked) | set(op.part_ids)
    core = _core(op.target_words)
    kept_rules = _rule_parts(deps) - linked
    phrases = [core] if kind != "change" and any(w not in STOPWORDS for w in words(core)) else []
    if kind == "entity":
        phrases += [n for e in entities for n in entity_names(e)]
    for part in parts:
        if part.id in kept_rules:
            continue
        if any(has_phrase(_text_of(part), p) for p in phrases if len(p) >= 3):
            stated.add(part.id)
        elif any(c.value and mentions_value(part.text, c.value, part.ts)
                 and set(words(f"{c.qualifier} {c.family}")) & set(words(part.text)) for c in selected):
            # model proposal, not approved: an unlinked part "states it" when it has the value and
            # names the slot or family. A change keeps parts that only name an older value.
            stated.add(part.id)
    stated.add(request.id)

    doomed_texts = [t for c in selected for t in (c.value, c.span, c.text, c.qualifier, c.family) if t]
    doomed_parts = [p for p in parts if p.id in stated]

    gone_claims: set[str] = set()
    gone_parts: set[str] = set()
    _delete_claims(deps, selected_ids, request, gone_claims)
    _delete_parts(deps, stated, request, gone_parts, gone_claims)

    # a selected fact is never "kept", even when its delete failed
    kept_claims = [c for c in deps.store.claims() if c.id not in gone_claims]
    kept_parts = deps.store.parts()
    # The request's own words count only when the deleted material says them too: how the user phrased
    # the request is not what is forgotten.
    deleted_words = {w for p in doomed_parts if p.id != request.id for w in words(_text_of(p))}
    term_sources = [*doomed_texts, *([w for w in words(core) if w in deleted_words] if kind != "change" else [])]
    terms = _rare_terms(term_sources, protected, kept_claims, kept_parts)
    values = [c.value for c in selected if c.value]
    needles = _needles([*phrases, *values, *(c.text for c in selected), *(c.span for c in selected)],
                       protected, kept_claims, kept_parts)

    # "Delete everywhere. Server logs text-free"
    dropped = [e for e in all_entities if e.id != USER_ID
               and not (kind == "possessive" and e.id in {x.id for x in entities})
               and (e.id in {c.subject_id for c in selected} or (kind == "entity" and e.id in {x.id for x in entities})
                    or any(has_phrase(_text_of(p), n) for p in doomed_parts for n in entity_names(e)))]
    entity_count = _drop_entities(deps, dropped)
    delete_actions = getattr(deps.store, "delete_actions", None)
    if delete_actions and needles:
        delete_actions(needles)
    ids = sorted(gone_claims | gone_parts | {request.message_id})
    deps.recorder.delete_traces(ids, needles)

    # "Leak scan clean in 3 passes?"
    passes, leaks, trace_leaks = 0, [], []
    for passes in range(1, SCAN_PASSES + 1):
        leaks = _leaks(deps, needles, _rule_parts(deps)) if needles else []
        trace_leaks = deps.recorder.scan_traces(needles) if needles else []
        if not leaks and not trace_leaks:
            break
        if passes == SCAN_PASSES:
            break
        rows = {t: {r for table, r in leaks if table == t} for t in ("parts", "claims", "entities", "actions")}
        _delete_claims(deps, rows["claims"], request, gone_claims)
        _delete_parts(deps, rows["parts"], request, gone_parts, gone_claims)
        if rows["entities"]:
            entity_count += _drop_entities(deps, [e for e in deps.store.entities() if e.id in rows["entities"]])
        if rows["actions"] and delete_actions:
            delete_actions(needles)
        deps.recorder.delete_traces(sorted(gone_claims | gone_parts), needles)

    quarantined = 0
    for table, row in leaks:                    # "Quarantine: out of search, answers, actions and egress"
        claim = deps.store.get_claim(row) if table == "claims" else None
        if claim:
            claim.status = "quarantined"        # parts have no status: the filter below covers them
            deps.store.update_claim(claim)
            _log(deps, "quarantine", row, request)
            quarantined += 1
    clean = not leaks and not trace_leaks

    # "Filter: rare terms, value hash, one-valued slot key"
    live_slots = {slot_of(c) for c in deps.store.claims() if c.status != "quarantined"}
    slot_keys = {slot_hash(subjects[c.id], c.predicate, c.qualifier) for c in selected
                 if c.qualifier and c.predicate in PREDICATES and not PREDICATES[c.predicate].many and slot_of(c) not in live_slots}
    value_needles = [v for v in _needles(values, protected, kept_claims, kept_parts)
                     if len(words(v)) <= MAX_VALUE_WORDS]
    if not clean:                               # what is still stored must not be served
        value_needles += [n for n in needles if len(words(n)) <= MAX_VALUE_WORDS]
    families = {norm_text(c.family) for c in selected if c.family} | ({norm_text(op.family)} - {""})
    counts = {"claims": len(gone_claims), "parts": len(gone_parts), "entities": entity_count,
              "passes": passes, "quarantined": quarantined, "trace_leaks": len(trace_leaks)}
    stone = Tombstone(id=f"t_{uuid.uuid4().hex[:12]}", ts=request.ts, counts=counts,
                      term_hashes=sorted(term_hash(t) for t in terms),
                      value_hashes=sorted({value_hash(v) for v in value_needles}),
                      slot_keys=sorted(slot_keys), families=sorted(family_hash(f) for f in families))
    deps.store.add_tombstone(stone)
    _log(deps, "forget", stone.id, request)
    return {"applied": True, "clean": clean, "tombstone_id": stone.id, **counts}
