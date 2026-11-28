"""Actions: made-up data, a fake model and a fake world."""
from __future__ import annotations

import json

from assistant import context
from assistant.agent import loop
from assistant.agent.checks import Checker, Rules
from assistant.contracts import AllowAll, Claim, Deps, LLMResult, Part, Usage
from assistant.memory.store import SqliteStore
from observability.recorder import JsonlRecorder

NOW = "2030-03-04T09:00:00+05:30"          # a Monday
PEOPLE = [{"id": "p_ada", "name": "Ada Quill", "slack": "@ada", "email": "ada@example.test"},
          {"id": "p_ada2", "name": "Ada Stone", "slack": "@ada.s", "email": "ada.stone@example.test"}]
EVENT = {"id": "e1", "title": "Budget sync", "start": "2030-03-05T10:00:00+05:30",
         "end": "2030-03-05T11:00:00+05:30", "status": "confirmed", "my_response": "accepted"}
INVITE = {"id": "e2", "title": "Overlap", "start": "2030-03-05T10:30:00+05:30",
          "end": "2030-03-05T11:30:00+05:30", "status": "confirmed", "my_response": "needsAction"}


class FakeWorld:
    def __init__(self, inbound: str = "hello"):
        self.calls, self.inbound = [], inbound

    def schemas(self, apps):
        names = ["slack_read_messages", "slack_send_message", "slack_schedule_message",
                 "calendar_create_event", "calendar_respond"]
        return [{"type": "function", "function": {"name": n, "description": n, "parameters": {
            "type": "object", "properties": {}}}} for n in names], NOW

    def call(self, name, args):
        self.calls.append((name, args))
        if name == "contacts_lookup":
            return {"result": [p for p in PEOPLE if args["query"].lower() in json.dumps(p).lower()]}
        if name == "calendar_list_events":
            return {"result": [EVENT]}
        if name == "calendar_get_event":
            return {"result": EVENT if args["event_id"] == "e1" else INVITE}
        if name == "slack_list_channels":
            return {"result": [{"name": "#crew"}]}
        if name == "slack_read_messages":
            return {"result": [{"text": self.inbound}]}
        return {"result": {"ok": True}}

    def writes(self):
        return [c for c in self.calls if c[0] in ("slack_send_message", "slack_schedule_message",
                                                  "calendar_create_event", "calendar_respond")]


class FakeModel:
    def __init__(self, replies):
        self.replies, self.seen = list(replies), []

    def chat(self, messages, **kw):
        self.seen.append((kw["purpose"], json.dumps(messages)))
        reply = self.replies.pop(0) if self.replies else "done"
        if isinstance(reply, str):
            return LLMResult(reply, [], "stop", Usage(), 1, "fake")
        calls = [{"id": f"c{i}", "function": {"name": n, "arguments": json.dumps(a)}}
                 for i, (n, a) in enumerate(reply)]
        return LLMResult("", calls, "tool_calls", Usage(), 1, "fake")


class Blocks(AllowAll):
    def blocks_text(self, text):
        return "zanzibar" in text.lower()


def make(model, guard=None, rule=False):
    store = SqliteStore()
    store.add_part(Part(id="m1#0", message_id="m1", ts=NOW, said_by="user", mode="direct",
                        text="Do not message Ada before noon.", channel="chat"))
    if rule:
        store.add_claim(Claim(id="c1", subject_id="user", predicate="standing_rule", qualifier="Ada", value="",
                              span="Do not message Ada before noon", origin="stated", status="current",
                              valid_from=NOW, observed_at=NOW, text="Do not message Ada before noon"))
    return Deps(store, model, JsonlRecorder(None), guard or AllowAll())


def go(deps, world, request="Tell Ada I am running late"):
    with context.request("act"):
        return loop.run(deps, request, {}, client=world)["reply"]


def checker(world, rules=None, request="do it"):
    return Checker(world.call, rules or Rules(), request, NOW, lambda t: False)


def test_request_is_not_saved_and_write_is_recorded():
    world = FakeWorld()
    deps = make(FakeModel([[("slack_send_message", {"to": "@ada", "text": "running late"})], "Sent."]))
    assert go(deps, world) == "Sent."
    assert len(deps.store.parts()) == 1 and not deps.store.claims()
    assert [a["tool"] for a in deps.store.actions()] == ["slack_send_message"]


def test_same_write_runs_once():
    send = [("slack_send_message", {"to": "@ada", "text": "hi"})]
    world = FakeWorld()
    go(make(FakeModel([send, send, "ok"])), world)
    assert len(world.writes()) == 1


def test_bare_first_name_and_invented_address_are_not_sent():
    for to in ("Ada", "ada@elsewhere.test"):
        world = FakeWorld()
        reply = go(make(FakeModel([[("slack_send_message", {"to": to, "text": "hi"})], "ok"])), world)
        assert not world.writes() and "kept as a draft" in reply


def test_standing_rule_turns_a_send_into_a_scheduled_send():
    rules = json.dumps({"rules": [{"type": "no_send", "who": ["Ada Quill"], "start": "00:00", "end": "12:00",
                                   "label": "not before noon"}]})
    world = FakeWorld()
    model = FakeModel([rules, [("slack_send_message", {"to": "@ada", "text": "late"})], "Scheduled."])
    go(make(model, rule=True), world)
    (name, args), = world.writes()
    assert name == "slack_schedule_message" and args["send_at"] == "2030-03-04T12:00:00+05:30"


def test_uncompiled_rules_block_the_send():
    world = FakeWorld()
    model = FakeModel(["not json", "still not json", [("slack_send_message", {"to": "@ada", "text": "x"})], "ok"])
    assert "could not be checked" in go(make(model, rule=True), world)
    assert not world.writes()


def test_double_booking_blocked_by_calendar_and_by_memory():
    clash = {"title": "t", "start": "2030-03-05T10:30:00+05:30", "end": "2030-03-05T11:30:00+05:30"}
    assert not checker(FakeWorld()).check("calendar_create_event", clash).ok
    free = {"title": "t", "start": "2030-03-05T15:00:00+05:30", "end": "2030-03-05T16:00:00+05:30"}
    assert checker(FakeWorld()).check("calendar_create_event", free).ok
    rules = Rules(busy=[{"who": [], "days": [], "date": "2030-03-05", "start": "14:30", "end": "15:30",
                         "label": "train"}])
    assert "train" in checker(FakeWorld(), rules).check("calendar_create_event", free).reason


def test_conflicting_accept_becomes_a_tentative_hold():
    verdict = checker(FakeWorld()).check("calendar_respond", {"event_id": "e2", "response": "accepted"})
    assert not verdict.ok and verdict.fix[1]["response"] == "tentative"


def test_cancel_needs_the_request_to_ask():
    assert not checker(FakeWorld()).check("calendar_cancel_event", {"event_id": "e1"}).ok
    assert checker(FakeWorld(), request="Cancel the sync").check("calendar_cancel_event", {"event_id": "e1"}).ok


def test_forgotten_fact_never_leaves():
    world = FakeWorld(inbound="the zanzibar plan")
    model = FakeModel([[("slack_read_messages", {"conversation": "#crew"})],
                       [("slack_send_message", {"to": "@ada", "text": "about Zanzibar"})],
                       "I mentioned Zanzibar.\nAll else is fine."])
    reply = go(make(model, guard=Blocks()), world)
    assert not world.writes() and "zanzibar" not in reply.lower()
    assert all("zanzibar" not in seen.lower() for _, seen in model.seen)


def test_loop_stops_at_the_turn_limit():
    model = FakeModel([[("slack_read_messages", {"conversation": "#crew"})]] * 20)
    assert go(make(model), FakeWorld()) == "I did not change anything."
    assert len(model.seen) <= loop.MAX_TURNS
