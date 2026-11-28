"""The code check that every write passes before it runs ("Check each write before it runs (26),
standing rules as compiled checks (25)"). A check that cannot be done fails.

model proposal, not approved: open item 25. One model call turns the memory lines that can limit a write
into the three rule shapes below. Code alone enforces them.
  no_send: {"who": [...], "days": [...], "start": "HH:MM", "end": "HH:MM"}   no message in this window
  busy:    {"days": [...], "date": "", "start", "end", "label"}              the user is not free
  never:   {"who": [...], "label"}                                           never write to this person
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Callable

from assistant.memory.common import norm_text, parse_ts

MESSAGE_TOOLS = ("slack_send_message", "slack_schedule_message", "email_send", "email_reply")
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_CLOCK = re.compile(r"([01]?\d|2[0-3]):([0-5]\d)")
# Quiet hours that start in the evening and state no end cover the night too, until the morning.
MORNING = "08:00"               # model proposal, not approved: the hour the night ends
EVENING = "17:00"               # model proposal, not approved: a later start is an evening start
_NO_END = ("", "23:59", "24:00", "00:00")      # how "no stated end" arrives from the rules call


@dataclass
class Verdict:
    ok: bool
    reason: str = ""
    # a reversible fix: the write to run in place of the one asked for
    fix: tuple[str, dict[str, Any]] | None = None


@dataclass
class Rules:
    no_send: list[dict[str, Any]] = field(default_factory=list)
    busy: list[dict[str, Any]] = field(default_factory=list)
    never: list[dict[str, Any]] = field(default_factory=list)
    failed: bool = False            # there were rule lines and they could not be compiled

    @staticmethod
    def parse(data: dict[str, Any] | None) -> "Rules":
        if data is None or not isinstance(data.get("rules"), list):
            return Rules(failed=True)
        rules = Rules()
        for raw in data["rules"]:
            if not isinstance(raw, dict):
                continue
            kind = raw.get("type")
            who = [str(w) for w in raw.get("who") or [] if w] if isinstance(raw.get("who"), list) else []
            days = [str(d)[:3].lower() for d in raw.get("days") or []] if isinstance(raw.get("days"), list) else []
            rule = {"who": who, "days": [d for d in days if d in DAYS], "date": str(raw.get("date") or "")[:10],
                    "start": str(raw.get("start") or ""), "end": str(raw.get("end") or ""),
                    "label": str(raw.get("label") or kind)}
            if (kind == "no_send" and rule["end"] in _NO_END and _CLOCK.fullmatch(rule["start"])
                    and rule["start"].zfill(5) >= EVENING):
                rule["end"] = MORNING
            if kind == "never" and who:
                rules.never.append(rule)
            elif kind in ("no_send", "busy") and _CLOCK.fullmatch(rule["start"]) and _CLOCK.fullmatch(rule["end"]):
                getattr(rules, kind).append(rule)
        return rules


# ------------------------------------------------------------------ time ----
def when(value: Any, now: str) -> datetime | None:
    """A time from a tool argument. One without an offset takes the offset of "now"."""
    stamp = parse_ts(str(value or ""))
    base = parse_ts(now)
    if stamp is None or base is None:
        return None
    return stamp.replace(tzinfo=base.tzinfo) if stamp.tzinfo is None else stamp.astimezone(base.tzinfo)


def windows(rule: dict[str, Any], around: datetime) -> list[tuple[datetime, datetime]]:
    """The rule's windows that start the day before, on, or the day after `around`."""
    out = []
    for shift in (-1, 0, 1):
        day = around + timedelta(days=shift)
        if rule["date"] and day.date().isoformat() != rule["date"]:
            continue
        if rule["days"] and DAYS[day.weekday()] not in rule["days"]:
            continue
        sh, sm = map(int, rule["start"].split(":"))
        eh, em = map(int, rule["end"].split(":"))
        start = day.replace(hour=sh, minute=sm, second=0, microsecond=0)
        end = day.replace(hour=eh, minute=em, second=0, microsecond=0)
        out.append((start, end if end > start else end + timedelta(days=1)))
    return out


# ------------------------------------------------------------------ who ----
def matches_who(who: list[str], contact: dict[str, Any] | None, raw: str) -> bool:
    """A doubtful match counts as a match: the rule then applies."""
    names = {norm_text(raw).lstrip("@#")}
    if contact:
        for key in ("name", "slack", "email", "id", "team", "title"):
            if contact.get(key):
                names.add(norm_text(str(contact[key])).lstrip("@#"))
        if contact.get("name"):
            names.add(norm_text(str(contact["name"])).split()[0])
    for entry in who:
        entry = norm_text(entry).lstrip("@#")
        if entry in ("*", "anyone", "everyone", "all") or entry in names:
            return True
    return False


class Checker:
    """`read(tool, args)` calls a read tool and returns {"result"} or {"error"}."""

    def __init__(self, read: Callable[[str, dict], dict], rules: Rules, request: str, now: str,
                 blocks_text: Callable[[str], bool]):
        self.read, self.rules, self.request, self.now = read, rules, request, now
        self.blocks_text = blocks_text
        self._channels: set[str] | None = None

    # ---------------------------------------------------- recipients ----
    def resolve(self, raw: str) -> tuple[dict[str, Any] | None, str]:
        """(contact or None for a channel, problem). Only an exact handle, address, id, channel or full
        name passes: a guessed address or a bare first name does not."""
        wanted = norm_text(str(raw)).strip()
        if not wanted:
            return None, "empty recipient"
        if wanted.startswith("#"):
            if self._channels is None:
                listed = self.read("slack_list_channels", {})
                if "result" not in listed:
                    return None, "the channel list could not be read"
                self._channels = {norm_text(str(c.get("name", ""))) for c in listed["result"] or []}
            return None, "" if wanted in self._channels else f"no channel {raw}"
        query = str(raw).strip().lstrip("@")
        if "@" in query:
            query = query.split("@")[0].split(".")[0]
        found = self.read("contacts_lookup", {"query": query})
        if "result" not in found:
            return None, "the contacts could not be read"
        exact = [c for c in found["result"] or []
                 if wanted in {norm_text(str(c.get(k) or "")) for k in ("slack", "email", "id", "name")}]
        if len(exact) != 1:
            return None, (f"'{raw}' is not exactly one contact. Use the exact slack handle or email "
                          f"from contacts_lookup")
        return exact[0], ""

    def _recipients(self, tool: str, args: dict) -> tuple[list[str], str]:
        if tool.startswith("slack_"):
            return [str(args.get("to") or "")], ""
        if tool == "email_send":
            out: list[str] = []
            for key in ("to", "cc"):
                value = args.get(key) or []
                out += [str(v) for v in value] if isinstance(value, list) else [v for v in str(value).split(",") if v]
            return out, "" if out else "no recipient"
        thread = self.read("email_read_thread", {"thread_id": args.get("thread_id")})
        if "result" not in thread:
            return [], "the email thread could not be read"
        mails = thread["result"]
        if isinstance(mails, dict):
            mails = mails.get("messages") or mails.get("emails") or []
        if not mails:
            return [], "the email thread is empty"
        last = mails[-1]
        people = [last.get("from")]
        if args.get("reply_all"):
            people += [*(last.get("to") or []), *(last.get("cc") or [])]
        return [str(p) for p in people if p], ""

    def _message(self, tool: str, args: dict) -> Verdict:
        text = str(args.get("text") or args.get("body") or "")
        if not text.strip():
            return Verdict(False, "empty message")
        people, problem = self._recipients(tool, args)
        if problem:
            return Verdict(False, problem)
        contacts = []
        for person in people:
            # a reply goes to addresses already on the thread: they need no contact card
            contact, problem = self.resolve(person)
            if problem and tool != "email_reply":
                return Verdict(False, problem)
            contacts.append((contact, person))
        for rule in self.rules.never:
            if any(matches_who(rule["who"], c, p) for c, p in contacts):
                return Verdict(False, f"standing rule: {rule['label']}")
        send_at = when(args.get("send_at") if tool == "slack_schedule_message" else self.now, self.now)
        if send_at is None:
            return Verdict(False, "the send time could not be read")
        if tool == "slack_schedule_message" and send_at <= when(self.now, self.now):
            return Verdict(False, f"send_at must be after now ({self.now})")
        allowed, blocking = send_at, ""
        for _ in range(8):                   # windows may chain
            moved = False
            for rule in self.rules.no_send:
                if rule["who"] and not any(matches_who(rule["who"], c, p) for c, p in contacts):
                    continue
                for start, end in windows(rule, allowed):
                    if start <= allowed < end:
                        allowed, blocking, moved = end, rule["label"], True
            if not moved:
                break
        else:
            return Verdict(False, f"standing rule: no allowed send time found ({blocking})")
        if not blocking:
            return Verdict(True)
        reason = f"standing rule: {blocking}"
        if tool.startswith("slack_") and not args.get("thread_id"):
            return Verdict(False, reason, ("slack_schedule_message", {
                "to": args.get("to"), "text": text, "send_at": allowed.isoformat()}))
        return Verdict(False, f"{reason}; it may be sent from {allowed.isoformat()}")

    # ---------------------------------------------------- calendar ----
    def conflicts(self, start: datetime, end: datetime, skip: str = "") -> tuple[list[str], str]:
        day = start.replace(hour=0, minute=0, second=0, microsecond=0)
        listed = self.read("calendar_list_events", {"start": day.isoformat(),
                                                     "end": (end + timedelta(days=1)).isoformat()})
        if "result" not in listed:
            return [], "the calendar could not be read"
        clashes = []
        for event in listed["result"] or []:
            a, b = when(event.get("start"), self.now), when(event.get("end"), self.now)
            if (event.get("id") == skip or event.get("status") == "cancelled"
                    or event.get("my_response") == "declined" or a is None or b is None):
                continue
            if a < end and start < b:
                clashes.append(f"{event.get('title')} {a.strftime('%H:%M')}-{b.strftime('%H:%M')}")
        for rule in self.rules.busy:
            for a, b in windows(rule, start):
                if a < end and start < b:
                    clashes.append(f"{rule['label']} {a.strftime('%H:%M')}-{b.strftime('%H:%M')} (from memory)")
        return list(dict.fromkeys(clashes)), ""

    def _free(self, start: Any, end: Any, skip: str = "") -> str:
        """Empty when the time is free and in the future."""
        a, b = when(start, self.now), when(end, self.now)
        if a is None or b is None or b <= a:
            return "the start and end times could not be read"
        if a < when(self.now, self.now):
            return f"the start is in the past (now is {self.now})"
        clashes, problem = self.conflicts(a, b, skip)
        return problem or (f"time conflict with: {'; '.join(clashes[:3])}" if clashes else "")

    def _event(self, event_id: Any) -> tuple[dict | None, str]:
        found = self.read("calendar_get_event", {"event_id": event_id})
        event = found.get("result")
        if not isinstance(event, dict):
            return None, "the event could not be read"
        if event.get("status") == "cancelled":
            return None, "the event is cancelled"
        return event, ""

    def _calendar(self, tool: str, args: dict) -> Verdict:
        if self.rules.failed:
            return Verdict(False, "the standing rules and busy times could not be checked")
        for person in args.get("attendees") or []:
            _, problem = self.resolve(person)
            if problem:
                return Verdict(False, problem)
        if tool == "calendar_create_event":
            problem = self._free(args.get("start"), args.get("end"))
            return Verdict(not problem, problem)
        event, problem = self._event(args.get("event_id"))
        if event is None:
            return Verdict(False, problem)
        if tool == "calendar_update_event":
            if args.get("start") or args.get("end"):
                problem = self._free(args.get("start") or event.get("start"),
                                     args.get("end") or event.get("end"), skip=str(event.get("id")))
            return Verdict(not problem, problem)
        if tool == "calendar_cancel_event":
            # model proposal, not approved: cancel for everyone only when the request itself says so
            if "cancel" in norm_text(self.request):
                return Verdict(True)
            return Verdict(False, "cancelling removes it for everyone and the request did not ask to cancel")
        if args.get("response") == "accepted":
            a, b = when(event.get("start"), self.now), when(event.get("end"), self.now)
            if a is None or b is None:
                return Verdict(False, "the event times could not be read")
            clashes, problem = self.conflicts(a, b, skip=str(event.get("id")))
            if problem:
                return Verdict(False, problem)
            if clashes:                      # the reversible fix: a tentative hold
                return Verdict(False, f"time conflict with: {'; '.join(clashes[:3])}",
                               ("calendar_respond", {**args, "response": "tentative"}))
        return Verdict(True)

    # ---------------------------------------------------- all writes ----
    def check(self, tool: str, args: dict[str, Any]) -> Verdict:
        if any(self.blocks_text(text) for text in strings(args)):
            return Verdict(False, "it contains something the user asked to forget")
        if tool in MESSAGE_TOOLS:
            if self.rules.failed:
                return Verdict(False, "the standing rules could not be checked")
            return self._message(tool, args)
        if tool.startswith("calendar_"):
            return self._calendar(tool, args)
        if tool == "reminders_create":
            due, base = when(args.get("due"), self.now), when(self.now, self.now)
            if due is None or due <= base:
                return Verdict(False, f"the due time must be a full date and time after now ({self.now})")
            return Verdict(True)
        if tool == "reminders_complete":
            return Verdict(True)
        if tool == "tasks_update":
            found = self.read("tasks_get", {"key": args.get("key")})
            if "result" not in found:
                return Verdict(False, "the ticket could not be read")
            if args.get("assignee"):
                _, problem = self.resolve(args["assignee"])
                if problem:
                    return Verdict(False, problem)
            return Verdict(True)
        if tool == "docs_comment":
            return Verdict(True)
        return Verdict(False, "there is no check for this write")


def strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for v in value.values() for s in strings(v)]
    if isinstance(value, list):
        return [s for v in value for s in strings(v)]
    return []
