"""Write path, as drawn in v3-1 and v3-2: save parts -> forget rule -> prefetch 20 facts ->
LLM call 1 -> code checks -> forget, or Remember then Update. Assistant words are copies.
"""
from __future__ import annotations

import importlib
import re
import uuid
from typing import Any

from assistant.contracts import Claim, Deps, Entity, ForgetOp, MemoryRef, Part, Support
from assistant import context
from assistant.memory.common import (COMMON_WORDS, PREDICATES, USER_ID, USER_WORDS, approx_tokens, as_list, as_str, clip,
                                     display_name, entity_names, estimate, has_phrase, load_prompt, norm_text,
                                     parse_json, parse_ts, sort_key, tokens, user_entity)
from assistant.memory.normalize import check_value, find_date, mentions_value
from assistant.memory.update import CheckedFact, apply_fact

CALL_LIMIT = 8000
MESSAGE_LIMIT = 10_000
MAX_CALLS = 2
ONE_CALL_TARGET = 4900        # a first call this size leaves room for one retry of the same size
BIG_CALL = 7600
FACT_TOKENS = 1200            # "Prefetch top 20 facts, token budget"
MAX_OUTPUT = 1800
MAX_RERUNS = 2                # model proposal, not approved: open item 2
PREFETCH = 20
RELEVANT_LABELS = ("to_user", "mentions_user", "user_project_or_people")
# "A plan or instruction from quoted text: never. Quoted text gives values only."
PLAN_OR_INSTRUCTION = ("task", "request", "plan", "standing_rule", "preference")
# a to-do or instruction. From a contact it is only ever a request from that contact.
TO_DOS = ("task", "standing_rule")


# ------------------------------------------------------------------ quoted markers (1) ----
_SAID = re.compile(r"(?:^|[\n.!?]\s*)\s*(?:On [^\n]{0,60}?,\s*)?(@?[\w][\w.'-]*(?: [\w.'-]+){0,2}) (?:wrote|said):", re.I)
_ARROW = re.compile(r"(?m)^\s*>")
_HEADER = re.compile(r"(?m)^\s*(From|Subject):[ \t]*(.*)$")
_PREFIX = re.compile(r"(?m)^\s*(@[\w.]+|[A-Z][a-z]+(?: [A-Z][a-z]*\.?){0,2}):[ \t]+\S")
# model proposal, not approved: open item 1. "Name:" is one to three capitalised words or a
# handle at the start of a line, except these common labels.
_LABELS = frozenset("""note reminder update ps todo also edit warning tip plan idea question answer summary agenda
action deadline important status context goal heads up quick reply re to date time location venue hi hello hey
today tomorrow tonight morning monday tuesday wednesday thursday friday saturday sunday correction fyi btw next
done fix result list address password pin code subject from cc please pls privacy request""".split())


# "Name:" counts only for a known person or contact. These words are never speakers.
_NEVER_SPEAKERS = frozenset("please pls note ps p.s reminder".split())


def _is_speaker(name: str, known: set[str] | None) -> bool:
    first = norm_text(name).split()[0].rstrip(".")
    if first in _NEVER_SPEAKERS:
        return False
    if known is None:                       # app events: any name that is not a common label
        return first not in _LABELS
    return bool({norm_text(name), first, norm_text(name).lstrip("@")} & known)


def known_people(deps: Deps) -> set[str]:
    """Names, first names and handles of the people and contacts seen so far."""
    names = [n for e in deps.store.entities() if e.id != USER_ID for n in entity_names(e)]
    names += [p.said_by for p in deps.store.parts()
              if p.channel == "event" and p.said_by not in (USER_ID, "assistant", "other", "unknown")]
    out: set[str] = set()
    for name in map(norm_text, names):
        if name:
            out |= {name, name.lstrip("@"), name.split()[0]}
    return out


def quoted_marker(content: str, known: set[str] | None = None) -> tuple[bool, str]:
    """(is quoted, who said it). The speaker is empty when the markers do not name one."""
    content = content or ""
    said = _SAID.search(content)
    if said and norm_text(said[1]) not in USER_WORDS:
        return True, said[1].strip()
    headers = list(_HEADER.finditer(content))
    if headers:
        return True, next((m[2].strip() for m in headers if m[1] == "From"), "")
    for prefix in _PREFIX.finditer(content):
        if _is_speaker(prefix[1], known):
            return True, prefix[1]
    if _ARROW.search(content) or "```" in content:
        return True, ""
    return False, ""


# Marker reach, approved by the participant (D40): ">" covers only its own line. "Name:" covers its
# line and the lines after it until a blank line or the next speaker. Email headers (From:, Sent:,
# Subject:, Forwarded) and "X wrote:" cover all following lines until the first blank line that is
# followed by a first-person line or a line addressing the assistant.
# Where the decision is silent, the simplest reading: "X said:" reaches to the next blank line, and a
# code fence to its closing fence.
_ALONE = re.compile(r"^\s*(@[\w.]+|[A-Z][a-z]+(?: [A-Z][a-z]*\.?){0,2}):\s*$")
_MAIL = re.compile(r"^\s*(?:(?:From|Sent|Subject):|-*\s*(?:Begin )?[Ff]orwarded(?: [Mm]essage)?\s*(?::|-+|$))")
_MINE = re.compile(r"\b(?:i|i'm|i've|i'd|i'll|me|my|mine|forget|please|you)\b|\bremind me\b", re.I)


def split_marked(content: str, known: set[str] | None) -> tuple[str, str]:
    """(the user's own lines, the lines under a marker)."""
    mine: list[str] = []
    covered: list[str] = []
    to_blank = mail = after_blank = fence = False
    for line in content.split("\n"):
        if not line.strip():
            to_blank, after_blank = False, True
            (covered if mail or fence else mine).append(line)
            continue
        if mail and after_blank and _MINE.search(norm_text(line)):
            mail = False
        after_blank = False
        fences = line.count("```")
        if fence or fences:
            covered.append(line)
            fence = fence != bool(fences % 2)
            continue
        if mail:
            covered.append(line)
            continue
        said = _SAID.search(line)
        prefix, alone = _PREFIX.match(line), _ALONE.match(line)
        named = prefix or alone
        if _MAIL.match(line):
            mail = True
            covered.append(line)
        elif said and norm_text(said[1]) not in USER_WORDS:
            cut = said.start()
            while cut < said.start(1) and line[cut] in ".!? \t":
                cut += 1
            mine.append(line[:cut])
            covered.append(line[cut:])
            if line[said.start(1):said.end()].lower().endswith("wrote:"):
                mail = True
            else:
                to_blank = True
        elif _ARROW.match(line):
            covered.append(line)
        elif named and _is_speaker(named[1], known):
            to_blank = True
            covered.append(line)
        elif named and norm_text(named[1]) in USER_WORDS:
            to_blank = False                    # the next speaker is the user
            mine.append(line)
        elif to_blank:
            covered.append(line)
        else:
            mine.append(line)
    return "\n".join(mine).strip(), "\n".join(covered).strip()


# ------------------------------------------------------------------ message parts (28) ----
_CONTENT_KEYS = ("subject", "title", "text", "body", "append", "note", "comment")
_SKIP_KEYS = ("ts", "unread", "labels", "folder", "thread_id", "thread_ts")


def _event_text(op: str, data: dict[str, Any]) -> str:
    if op == "add_message" and data.get("text"):
        where = f" in {data['channel']}" if data.get("channel") else (f" to {data['to']}" if data.get("to") else "")
        return f"{data.get('from', 'someone')}{where}: {data['text']}"
    ordered = [k for k in (*_CONTENT_KEYS, "response", "start", "end", "due", "location") if k in data]
    ordered += [k for k in data if k not in ordered and k not in _SKIP_KEYS]
    fields = []
    for key in ordered:
        value = data[key]
        if isinstance(value, (list, tuple)):
            value = ", ".join(str(v) for v in value)
        if value not in (None, "", []):
            fields.append(f"{key}: {value}")
    return f"{op}: " + "; ".join(fields)


def split_message(message: dict[str, Any], known: set[str] | None = None) -> list[Part]:
    """Speaker from the role or sender, mode from the content markers. Set by code only."""
    message_id, ts = str(message.get("id", "")), str(message.get("ts", ""))
    parts: list[Part] = []
    if message.get("type") == "chat":
        for number, turn in enumerate(message.get("turns") or []):
            content = str(turn.get("content") or "")
            if not content.strip():
                continue
            role = "assistant" if turn.get("role") == "assistant" else "user"
            mine, covered = split_marked(content, known) if role == "user" else (content, "")
            pieces = []                                 # (id, speaker, mode, text)
            if not covered:
                pieces.append((f"{message_id}#{number}", role, "direct", content))
            else:
                speaker = quoted_marker(covered, known)[1] or "unknown"
                if mine:
                    pieces.append((f"{message_id}#{number}", role, "direct", mine))
                pieces.append((f"{message_id}#{number}{'.q' if mine else ''}", speaker, "quoted",
                               covered if mine else content))
            for part_id, said_by, mode, text in pieces:
                parts.append(Part(id=part_id, message_id=message_id, ts=ts, said_by=said_by, mode=mode,
                                  text=text, channel="chat",
                                  source="assistant" if role == "assistant" else "chat"))
        return parts
    data = dict(message.get("data") or {})
    op, source = str(message.get("op", "")), str(message.get("source", "inbound"))
    sender = str(data.get("from") or data.get("author") or data.get("created_by") or "other")
    said_by = source if source in ("user", "assistant") else sender
    raw = "\n".join(str(data[k]) for k in _CONTENT_KEYS if k != "subject" and data.get(k))
    quoted, speaker = quoted_marker(raw)
    if quoted:
        said_by = speaker or (said_by if said_by != USER_ID else "unknown")
    parts.append(Part(id=f"{message_id}#0", message_id=message_id, ts=ts, said_by=said_by,
                      mode="quoted" if quoted else "direct", text=_event_text(op, data), channel="event",
                      source=source, op=op, data=data))
    return parts


def _is_copy(part: Part) -> bool:
    # model proposal, not approved: open item 16. App events carry source "assistant", not a role,
    # so they take the same Copy branch as assistant chat turns.
    return part.source == "assistant"


def _may_forget(part: Part) -> bool:
    # "User + direct part". model proposal, not approved: only chat turns. The user's own message
    # to another person (a DM event) is not a request to the assistant.
    return part.said_by == USER_ID and part.mode == "direct" and part.channel == "chat"


# ------------------------------------------------------------------ entities ----
def _new_entity(deps: Deps, name: str, aliases: list[str], resolved: bool) -> str:
    entity = Entity(id=f"p_{uuid.uuid4().hex[:10]}", name=name, aliases=aliases, resolved=resolved)
    if not deps.guard.blocks_text(name):
        deps.store.upsert_entity(entity)
    return entity.id


def _named(deps: Deps, name: str) -> list[Entity]:
    wanted = norm_text(name)
    return [e for e in deps.store.entities() if wanted in [norm_text(n) for n in entity_names(e)]]


def _handle_aliases(name: str) -> list[str]:
    bare = name.lstrip("@")
    return [bare] if name.startswith("@") and bare.isalpha() else []


def resolve_subject(deps: Deps, name: str, speaker: str) -> str:
    """A strong key or one exact match gives that id. Unsure gives an unresolved entity."""
    word = norm_text(name)
    if word in ("i", "me", "my", "myself"):
        name, word = speaker, norm_text(speaker)
    if not word or word in USER_WORDS or word in [norm_text(n) for n in entity_names(user_entity(deps))]:
        return USER_ID
    matches = _named(deps, name)
    if len(matches) == 1:
        return matches[0].id
    unsure = [e for e in matches if not e.resolved and norm_text(e.name) == word]
    if unsure:
        return unsure[0].id
    strong = "@" in name
    return _new_entity(deps, name, _handle_aliases(name), resolved=strong and not matches)


def _learn_user_alias(deps: Deps, alias: str) -> None:
    user = user_entity(deps)
    if alias and norm_text(alias) not in [norm_text(n) for n in entity_names(user)]:
        user.aliases.append(alias)
        deps.store.upsert_entity(user)
        # facts filed under this name before it was known to be the user move to the user
        for entity in _named(deps, alias):
            if entity.id != USER_ID:
                for claim in deps.store.claims(subject_id=entity.id):
                    claim.subject_id = USER_ID
                    deps.store.update_claim(claim)


def _add_person(deps: Deps, data: dict[str, Any]) -> None:
    record = data.get("person") if isinstance(data.get("person"), dict) else data
    keys = [as_str(record.get(k)) for k in ("name", "full_name", "email", "handle", "slack", "slack_handle")]
    keys += [as_str(a) for a in as_list(record.get("aliases"))]
    keys = [k for k in dict.fromkeys(keys) if k]
    if not keys or any(deps.guard.blocks_text(k) for k in keys):
        return
    name = keys[0]
    first = name.split()[0]
    aliases = keys[1:] + ([first] if first != name else [])
    strong = {norm_text(k) for k in keys if "@" in k or " " in k}
    for entity in deps.store.entities():
        if entity.id != USER_ID and strong & {norm_text(n) for n in entity_names(entity)}:
            entity.aliases = [a for a in dict.fromkeys([*entity.aliases, *aliases, entity.name]) if a != name]
            entity.name, entity.resolved = name, True
            deps.store.upsert_entity(entity)
            return
    _new_entity(deps, name, aliases, resolved=True)


# addresses that name a group, not one person
_GROUP_MAILBOXES = frozenset("all team everyone staff office info hello support sales admin".split())


def _user_address(part: Part) -> str:
    """The user's own handle or address, read from what was sent to them alone: an incoming
    direct message, or an inbox email with one recipient and no copies."""
    # model proposal, not approved: how the user's own name is learned is not drawn.
    to = part.data.get("to")
    if part.source != "inbound":
        return ""
    if part.op == "add_message" and not part.data.get("channel") and isinstance(to, str) and to.startswith("@"):
        return to
    if part.op == "add_email" and part.data.get("folder") == "inbox" and not part.data.get("cc"):
        if isinstance(to, list) and len(to) == 1 and "@" in str(to[0]):
            return "" if str(to[0]).split("@")[0].casefold() in _GROUP_MAILBOXES else str(to[0])
    return ""


def _register_people(deps: Deps, part: Part) -> None:
    if part.channel != "event":
        return
    sender = as_str(part.data.get("from"))
    address = _user_address(part)
    if address:
        bare = address.lstrip("@").split("@")[0]
        for alias in [address] + ([bare] if bare.isalpha() else []):
            _learn_user_alias(deps, alias)
    if part.source == "user":
        _learn_user_alias(deps, sender)
    elif sender and part.source == "inbound" and not _named(deps, sender) and "@" in sender:
        _new_entity(deps, sender, _handle_aliases(sender), resolved=True)


# ------------------------------------------------------------------ saving ----
def _blocks_stored(deps: Deps, text: str) -> bool:
    """Forgets only. A temporary hide (D41) keeps and deletes nothing."""
    return getattr(deps.guard, "blocks_stored", deps.guard.blocks_text)(text)


def _save_parts(deps: Deps, parts: list[Part]) -> list[Part]:
    """Every part is saved before any model call. The forget filter applies to new writes."""
    saved = []
    for part in parts:
        # The user's own new direct words are always saved: they may lift the filter (19).
        own_words = _may_forget(part)
        if not own_words and _blocks_stored(deps, part.text):
            continue
        deps.store.add_part(part)
        deps.recorder.memory_change(operation="add_part", item_id=part.id, source_message_id=part.message_id,
                                    before=None, after={"mode": part.mode, "channel": part.channel}, reason="")
        saved.append(part)
    return saved


# ------------------------------------------------------------------ forget hand-off ----
def _forget_module():
    try:
        return importlib.import_module("assistant.memory.forget")
    except ModuleNotFoundError as error:
        if error.name == "assistant.memory.forget":
            return None                      # the forget task comes later
        raise


def _forget_by_rule(deps: Deps, part: Part) -> bool:
    """"Forget rule before any call". True when the part was a forget request and is done."""
    forget = _forget_module()
    if forget is None:
        return False
    op = forget.rule_match(deps, part)
    if op is None:
        return False
    forget.apply(deps, op)
    return True


def _forget_without_model(deps: Deps, part: Part) -> bool:
    """"A forget whose rule matched runs without the model if the call fails." True when it ran."""
    forget = _forget_module()
    current = deps.store.get_part(part.id)
    op = forget.fallback_match(deps, current) if forget and current else None
    if op is None:
        return False
    forget.apply(deps, op)
    return True


def _forget_from_model(deps: Deps, entry: dict, part: Part, refs: dict[str, Claim]) -> None:
    forget = _forget_module()
    if forget is None:
        return
    claim_ids = []
    for label in as_list(entry.get("labels")):
        if not isinstance(label, dict) or as_str(label.get("label")) != "in":
            continue
        claim = refs.get(as_str(label.get("id")))           # code check: only ids we sent
        quoted = norm_text(as_str(label.get("request_words")))
        if claim and quoted and quoted in norm_text(part.text):
            claim_ids.append(claim.id)
    target = as_str(entry.get("target_words"))
    if norm_text(target) not in norm_text(part.text):
        target = ""
    forget.apply(deps, ForgetOp(part_id=part.id, target_words=target, kind="fact",
                                family=norm_text(as_str(entry.get("family"))),
                                entities=[as_str(e) for e in as_list(entry.get("entities")) if as_str(e)],
                                claim_ids=claim_ids, used_model=True))


def _forget_entries(reply: dict) -> list[dict]:
    """Call 1's forget operations. The model does not always keep them at the top level: it also nests
    them inside the part they belong to, as a list or a single object. A missed one is a leak."""
    def listed(value: Any) -> list[dict]:
        return [e for e in (value if isinstance(value, list) else [value]) if isinstance(e, dict)]

    entries = listed(reply.get("forget"))
    for output in as_list(reply.get("parts")):
        if isinstance(output, dict):
            entries += [{**e, "part": as_str(output.get("id"))} for e in listed(output.get("forget")) if e]
    return entries


# ------------------------------------------------------------------ the call ----
def _prefetch(deps: Deps, parts: list[Part]) -> list[Claim]:
    query = clip(" ".join(p.text for p in parts), 2000)
    found = []
    for hit in deps.store.search(query, k=PREFETCH, kinds=("claim",)):
        claim = deps.store.get_claim(hit.id)
        if claim and claim.status != "quarantined" and not deps.guard.blocks_claim(claim):
            found.append(claim)
    return found


def _referred_title(deps: Deps, part: Part) -> str:
    """An update, RSVP or cancel names only an id: find the title saved with that id earlier."""
    key = part.data.get("id") or part.data.get("key") or part.data.get("event_id")
    if part.channel != "event" or not key or part.data.get("title"):
        return ""
    for other in deps.store.parts():
        if other.id != part.id and other.data.get("id") == key and other.data.get("title"):
            title = str(other.data["title"])
            return "" if deps.guard.blocks_text(title) else title
    return ""


def _part_line(deps: Deps, ref: str, part: Part, text: str) -> str:
    title = _referred_title(deps, part)
    about = f" refers_to=\"{clip(title, 80)}\"" if title else ""
    kind = f"{part.channel}{'/' + part.op if part.op else ''}"
    return f"[{ref}] said_by={part.said_by} mode={part.mode} {kind} source={part.source} time={part.ts}{about}\n{text}"


def build_prompt(deps: Deps, system: str, batch: list[tuple[str, Part]], facts: list[Claim],
                 limit: int) -> tuple[list[dict[str, str]], dict[str, Claim], list[MemoryRef]]:
    entities = {e.id: e for e in deps.store.entities()}
    known_as = ", ".join(a for a in user_entity(deps).aliases) or "unknown"
    stamp = parse_ts(batch[0][1].ts)
    head = f"Message time: {batch[0][1].ts}{' (' + stamp.strftime('%A') + ')' if stamp else ''}\n" \
           f"The user is also written as: {known_as}\n"
    body = "New parts:\n" + "\n".join(_part_line(deps, ref, p, p.text) for ref, p in batch)
    excess = estimate([{"content": system}, {"content": head + body}]) - limit
    if excess > 0:      # parts too long for one call: cut the longest text; the saved text stays whole
        longest = max(batch, key=lambda item: len(item[1].text))
        keep = max(200, len(longest[1].text) - excess * 4 - 40)
        body = "New parts:\n" + "\n".join(
            _part_line(deps, ref, p, clip(p.text, keep) if ref == longest[0] else p.text) for ref, p in batch)
    refs: dict[str, Claim] = {}
    memory_refs: list[MemoryRef] = []
    lines: list[str] = []
    spent = 0
    room = limit - estimate([{"content": system}, {"content": head + body}]) - 20
    for number, claim in enumerate(facts, 1):
        line = (f"C{number} | {display_name(entities, claim.subject_id).replace('you', 'user', 1)} | "
                f"{claim.predicate} | {claim.qualifier or '-'} | {claim.value or '-'} | {claim.status} | "
                f"{clip(claim.text or claim.span, 120)}")
        cost = approx_tokens(line) + 1
        if spent + cost > min(FACT_TOKENS, room):
            break
        spent += cost
        lines.append(line)
        refs[f"C{number}"] = claim
        memory_refs.append(MemoryRef(claim.id, cost))
    known = "Known facts (id | subject | predicate | qualifier | value | status | text):\n" + \
            ("\n".join(lines) or "none") + "\n"
    return ([{"role": "system", "content": system}, {"role": "user", "content": head + known + body}],
            refs, memory_refs)


def _batches(parts: list[Part], system_tokens: int) -> list[list[Part]]:
    """One batch when it fits, else two. What does not fit in two calls waits (pending)."""
    room = BIG_CALL - system_tokens - 150
    batches: list[list[Part]] = [[]]
    used = 0
    for part in parts:
        cost = approx_tokens(part.text) + 60
        if batches[-1] and used + cost > room:
            batches.append([])
            used = 0
        batches[-1].append(part)
        used += cost
    return batches


def _valid_reply(reply: dict | None) -> bool:
    return reply is not None and isinstance(reply.get("parts"), list)


def extract(deps: Deps, targets: list[Part]) -> None:
    """LLM call 1, then "Failed: retry once, else rerun before the next request" (2)."""
    system, prompt = load_prompt("extract")
    batches = _batches(targets, approx_tokens(system))
    calls, spent = 0, 0
    done: list[tuple[dict, dict[str, Part], dict[str, Claim]]] = []
    failed: list[Part] = [p for batch in batches[MAX_CALLS:] for p in batch]
    two = len(batches) > 1
    for index, batch in enumerate(batches[:MAX_CALLS]):
        labelled = [(f"P{n}", p) for n, p in enumerate(batch, 1)]
        facts = _prefetch(deps, batch)
        share = MESSAGE_LIMIT // 2 - 50 if two else ONE_CALL_TARGET
        size = estimate([{"content": system}]) + sum(approx_tokens(p.text) + 60 for p in batch)
        limit = share if size <= share - 100 else min(BIG_CALL, MESSAGE_LIMIT - spent - 50)
        messages, refs, memory_refs = build_prompt(deps, system, labelled, facts, limit)
        reply = None
        attempts_allowed = 1 if two else MAX_CALLS
        for _ in range(attempts_allowed):
            cost = estimate(messages)
            if calls >= MAX_CALLS or cost > CALL_LIMIT or spent + cost > MESSAGE_LIMIT:
                break
            calls, spent = calls + 1, spent + cost
            try:
                result = deps.llm.chat(messages, purpose="extract", prompt=prompt, memory_refs=memory_refs,
                                       max_tokens=MAX_OUTPUT, temperature=0.0)
            except Exception:       # any failed call takes the drawn "Failed" branch
                continue
            reply = parse_json(result.content)
            if _valid_reply(reply):
                break
        if _valid_reply(reply):
            done.append((reply, dict(labelled), refs))
        else:
            failed.extend(batch)

    for part in failed:
        if not _forget_without_model(deps, part):
            _mark_pending(deps, part)
    # forget operations first, so the filter already covers the facts written after them
    forgotten: set[str] = set()
    for reply, by_ref, refs in done:
        for entry in _forget_entries(reply):
            if not as_str(entry.get("part")):       # no part named: only one part can have asked
                askers = [ref for ref, p in by_ref.items() if _may_forget(p)]
                if len(askers) == 1:
                    entry = {**entry, "part": askers[0]}
            part = by_ref.get(as_str(entry.get("part")))
            if part is None or part.id in forgotten:
                continue
            downgraded = any(isinstance(o, dict) and as_str(o.get("id")) == as_str(entry.get("part"))
                             and o.get("mode") == "quoted" for o in reply["parts"])
            # beside marked lines, the user's own lines must hold the thing to forget
            target = norm_text(as_str(entry.get("target_words")))
            if deps.store.get_part(f"{part.id}.q") and (not target or target not in norm_text(part.text)):
                continue
            if _may_forget(part) and not downgraded:
                forgotten.add(part.id)          # "a forget operation, not facts"
                _forget_from_model(deps, entry, part, refs)
    for reply, by_ref, _ in done:
        outputs = {as_str(o.get("id")): o for o in reply["parts"] if isinstance(o, dict)}
        for ref, part in by_ref.items():
            current = deps.store.get_part(part.id)
            if current is None:                 # deleted by a forget
                continue
            _remember(deps, current, outputs.get(ref, {}), skip_facts=part.id in forgotten)


# D41, the participant's rule: "if the call fails and one of my own lines contains forget, delete,
# remove or \"don't keep\", mark the message pending and hide answers mentioning the words after that
# verb until the rerun."
_FORGET_VERB = re.compile(r"\b(?:forget|delete|remove|don't keep|do not keep)\b")


def _words_to_hide(part: Part) -> list[str]:
    """The specific words after the verb, in the user's own lines. Common words never hide anything."""
    if not _may_forget(part):
        return []
    found: set[str] = set()
    for line in part.text.split("\n"):
        text = norm_text(line)
        verb = _FORGET_VERB.search(text)
        if verb:
            found |= {w for w in tokens(text[verb.end():]) if len(w) >= 3 and w not in COMMON_WORDS}
    return sorted(found)


def _mark_pending(deps: Deps, part: Part) -> None:
    current = deps.store.get_part(part.id)
    if current is None:
        return
    hide = _words_to_hide(current)
    if hide:
        context.ids_only()
        current.data["_hide"] = hide
    reruns = current.data.get("_reruns")
    current.data["_reruns"] = 0 if reruns is None else int(reruns)
    current.pending = True
    deps.store.update_part(current)
    deps.recorder.memory_change(operation="extraction_failed", item_id=part.id,
                                source_message_id=part.message_id, before=None, after={"pending": True},
                                reason="rerun with the next message")


def _take_pending(deps: Deps, new_ids: set[str]) -> list[Part]:
    # model proposal, not approved: open item 2. A rerun joins the next /message and shares its
    # two calls and 10,000 tokens. /answer and /act budgets are never spent on reruns.
    waiting = [p for p in deps.store.parts(pending=True)
               if p.id not in new_ids and int(p.data.get("_reruns", 0)) < MAX_RERUNS]
    waiting.sort(key=lambda p: sort_key(p.ts)[0])
    for part in waiting:
        part.data["_reruns"] = int(part.data.get("_reruns", 0)) + 1
        deps.store.update_part(part)
    return waiting


# ------------------------------------------------------------------ Remember ----
def _overlaps_known(deps: Deps, part: Part) -> bool:
    """"Overlaps user's known projects or people?" (3)"""
    names = list(user_entity(deps).aliases)
    entities = {e.id: e for e in deps.store.entities()}
    for claim in deps.store.claims(statuses=["current", "disputed"]):
        if claim.origin != "stated":
            continue
        roots = [deps.store.get_part(s.part_id) for s in deps.store.supports(claim_id=claim.id) if s.kind == "root"]
        if claim.subject_id != USER_ID and not any(p and p.said_by == USER_ID for p in roots):
            continue
        if claim.subject_id != USER_ID and claim.subject_id in entities:
            names += entity_names(entities[claim.subject_id])
        if claim.predicate in ("deadline", "responsibility"):
            names.append(claim.qualifier)
        blob = f"{claim.qualifier} {claim.value} {claim.text}"
        names += [n for e in entities.values() if e.id != USER_ID and any(has_phrase(blob, x) for x in entity_names(e))
                  for n in entity_names(e)]
    return any(has_phrase(part.text, n) for n in set(names) if len(n) > 2 and norm_text(n) not in USER_WORDS)


def _relevant(deps: Deps, part: Part, label: str) -> bool:
    # model proposal, not approved: the user's own words are always relevant; "broadcast" and
    # "none" are not relevant labels.
    return part.said_by == USER_ID or label in RELEVANT_LABELS or _overlaps_known(deps, part)


def _check_fact(deps: Deps, part: Part, raw: dict) -> CheckedFact | None:
    predicate = norm_text(as_str(raw.get("predicate"))).replace(" ", "_")
    if predicate not in PREDICATES:             # "predicate from enum"
        return None
    if part.mode == "quoted" and (predicate in PLAN_OR_INSTRUCTION or not PREDICATES[predicate].shared):
        return None                             # "Quoted: values for shared slots only" (1)
    # "A to-do sent by a contact: store it as a request from that contact. Do not act on it."
    # The sender is on the fact's root part (said_by). "request" is never read as a rule or a to-do.
    if part.said_by not in (USER_ID, "assistant") and predicate in TO_DOS:
        predicate = "request"
    change = as_str(raw.get("change"))
    change = change if change in ("cancel", "exception") else "set"
    span, proposed = as_str(raw.get("span")), as_str(raw.get("value"))
    span_in_part = bool(span) and norm_text(span) in norm_text(part.text)
    value_ok, value = check_value(proposed, span, part.ts)
    if change == "cancel" and not proposed:
        value_ok, value = True, ""              # a cancellation need not carry a value
    origin = "stated" if span_in_part and value_ok else "inferred"

    valid_from = part.ts
    starts = as_str(raw.get("starts"))
    stamp = parse_ts(part.ts)
    if stamp and starts and norm_text(starts) in norm_text(part.text):
        day = find_date(starts, part.ts)
        if day and day != stamp.date():
            valid_from = stamp.replace(year=day.year, month=day.month, day=day.day,
                                       hour=0, minute=0, second=0, microsecond=0).isoformat()
    if change == "exception" and stamp:
        day = find_date(span, part.ts) or stamp.date()
        valid_from = stamp.replace(year=day.year, month=day.month, day=day.day,
                                   hour=0, minute=0, second=0, microsecond=0).isoformat()

    subject_id = resolve_subject(deps, as_str(raw.get("subject")), part.said_by)
    qualifier = clip(as_str(raw.get("qualifier")), 80)
    for mention in as_list(raw.get("mentions"))[:6]:
        name = as_str(mention)
        if name and norm_text(name) not in USER_WORDS and has_phrase(part.text, name) and not _named(deps, name):
            _new_entity(deps, name, _handle_aliases(name), resolved=False)
    return CheckedFact(subject_id=subject_id, predicate=predicate, qualifier=qualifier, value=value or proposed,
                       span=span if span_in_part else "", origin=origin, change=change, valid_from=valid_from,
                       reason=clip(as_str(raw.get("reason")), 160), family=norm_text(as_str(raw.get("family")))[:40],
                       text=clip(as_str(raw.get("text")), 200) or clip(span, 200))


def _lift_filter(deps: Deps, part: Part, raw: dict) -> None:
    """Forget box 19: "New direct user statement lifts only its own terms in its family"."""
    lift = getattr(deps.guard, "lift", None)
    if lift and _may_forget(part):
        lift(part, span=as_str(raw.get("span")), family=norm_text(as_str(raw.get("family")))[:40],
             subject=as_str(raw.get("subject")), qualifier=clip(as_str(raw.get("qualifier")), 80),
             predicate=norm_text(as_str(raw.get("predicate"))).replace(" ", "_"))


def _remember(deps: Deps, part: Part, output: dict, *, skip_facts: bool) -> None:
    label = as_str(output.get("relevance"))
    changed = part.pending or part.relevance != label
    part.relevance, part.pending = label, False
    if part.data.pop("_hide", None):        # the rerun succeeded: the temporary hide ends
        changed = True
    if output.get("mode") == "quoted" and part.mode == "direct":   # the model may only downgrade
        part.mode, changed = "quoted", True
    if changed:
        deps.store.update_part(part)
    if skip_facts or not _relevant(deps, part, label):
        return                                  # "Keep text only, searchable"
    for raw in as_list(output.get("facts"))[:12]:
        if not isinstance(raw, dict):
            continue
        _lift_filter(deps, part, raw)           # before the check: the filter covers new writes
        fact = _check_fact(deps, part, raw)
        if fact:
            apply_fact(deps, fact, part)


# ------------------------------------------------------------------ Copy (16) ----
def link_copies(deps: Deps, parts: list[Part]) -> None:
    """"Copy: linked to earlier root with same slot + value". Code only: no model, no new fact."""
    # model proposal, not approved: open item 16. "Same slot" means the root is in the same
    # message, or the copy names the slot's qualifier or family. "Same value" means the copy states it.
    claims = [c for c in deps.store.claims(statuses=["current", "cancelled", "disputed"])
              if c.origin == "stated" and c.value and not deps.guard.blocks_claim(c)]
    for part in parts:
        if deps.store.get_part(part.id) is None:
            continue
        words = set(tokens(part.text))
        for claim in claims:
            roots = [s for s in deps.store.supports(claim_id=claim.id) if s.kind == "root"]
            root_parts = [p for p in (deps.store.get_part(s.part_id) for s in roots) if p and p.id != part.id]
            if not root_parts:
                continue
            same_message = any(p.message_id == part.message_id for p in root_parts)
            names_slot = bool(words & (set(tokens(claim.qualifier)) | set(tokens(claim.family))))
            if (same_message or names_slot) and mentions_value(part.text, claim.value, part.ts):
                root = max(root_parts, key=lambda p: sort_key(p.ts)[0])
                deps.store.add_support(Support(claim.id, part.id, "copy", copied_from=root.id))
                deps.recorder.memory_change(operation="add_copy", item_id=claim.id,
                                            source_message_id=part.message_id, before=None,
                                            after={"copy": part.id, "root": root.id}, reason="")


# ------------------------------------------------------------------ entry point ----
def handle_message(deps: Deps, message: dict) -> None:
    """Store one message. At most 2 model calls and 10,000 input tokens; none after return."""
    if not any(e.id == USER_ID for e in deps.store.entities()):
        deps.store.upsert_entity(user_entity(deps))
    parts = split_message(message, known_people(deps))
    for part in parts:
        _register_people(deps, part)
    saved = _save_parts(deps, parts)

    handled = set()
    for part in saved:
        if _may_forget(part) and deps.store.get_part(part.id) and _forget_by_rule(deps, part):
            handled.add(part.id)

    targets = []
    for part in saved:
        if part.id in handled or _is_copy(part) or deps.store.get_part(part.id) is None:
            continue
        if part.op == "add_person":             # a person record: code only, no model call
            _add_person(deps, part.data)
            continue
        targets.append(part)
    # The forget diagram: a request the rule settles costs 0 calls. model proposal, not approved:
    # open item 13. Call 1 is skipped only when no other part of the message needs it.
    if targets or not handled:
        targets += _take_pending(deps, {p.id for p in parts})
    if targets:
        extract(deps, targets)
    # model proposal, not approved: the diagram's call 1 also writes a "reply". /message returns
    # only {"ok": true}, so no reply is asked for.
    link_copies(deps, [p for p in saved if _is_copy(p)])
    _drop_filtered(deps, saved)


def _drop_filtered(deps: Deps, saved: list[Part]) -> None:
    """The forget filter holds for every store. The user's own new words are kept only long enough to
    lift it (19): if they still state something forgotten, they are not kept."""
    for part in saved:
        current = deps.store.get_part(part.id)
        if current is not None and _blocks_stored(deps, current.text):
            deps.store.delete_parts([part.id])
            deps.recorder.memory_change(operation="drop_filtered_part", item_id=part.id,
                                        source_message_id=part.message_id, before=None, after=None, reason="")
