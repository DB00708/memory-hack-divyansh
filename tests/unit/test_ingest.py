import json
import re
import sys
import types

from assistant.contracts import ForgetOp, ModelTimeout
from assistant.memory import ingest, recall
from m12_fakes import BlockWords, make_deps, person, seed

TS = "2030-03-04T09:00:00+05:30"          # a Monday


def chat(message_id, *turns, ts=TS):
    return {"id": message_id, "ts": ts, "type": "chat",
            "turns": [{"role": r, "content": c} for r, c in turns]}


def event(message_id, data, source="inbound", op="add_message", ts=TS):
    return {"id": message_id, "ts": ts, "type": "event", "source": source, "op": op, "data": data}


def fact(predicate, value, span, **extra):
    base = {"subject": "user", "predicate": predicate, "qualifier": "", "value": value, "span": span,
            "change": "set", "reason": "", "starts": "", "family": "", "text": "", "mentions": []}
    base.update(extra)
    return base


def reply(*facts, relevance="to_user", forget=(), part="P1", mode="direct"):
    return {"parts": [{"id": part, "relevance": relevance, "mode": mode, "facts": list(facts)}],
            "forget": list(forget)}


def claims(deps, **filters):
    return deps.store.claims(**filters)


def test_stated_fact_gets_canonical_value_support_and_change_log():
    deps = make_deps(reply(fact("deadline", "2030-03-24", "due Mar 24", qualifier="atlas")))
    ingest.handle_message(deps, chat("m1", ("user", "Atlas is due Mar 24")))
    [claim] = claims(deps)
    assert (claim.value, claim.origin, claim.status, claim.span) == ("2030-03-24", "stated", "current", "due Mar 24")
    assert deps.store.supports(claim_id=claim.id)[0].part_id == "m1#0"
    assert {c["operation"] for c in deps.recorder.changes} >= {"add_part", "set"}
    assert len(deps.llm.calls) == 1


def test_wrong_value_or_missing_span_is_inferred_and_never_current():
    deps = make_deps(reply(fact("deadline", "2030-03-25", "due Mar 24", qualifier="atlas"),
                           fact("identifier", "12", "code is 12", qualifier="gate")))
    ingest.handle_message(deps, chat("m1", ("user", "Atlas is due Mar 24")))
    assert {(c.origin, c.status) for c in claims(deps)} == {("inferred", "ambiguous")}


def test_new_value_closes_old_and_versions_follow_start_date():
    deps = make_deps(reply(fact("schedule", "07:00", "swim at 7 am", qualifier="swim")),
                     reply(fact("schedule", "18:00", "swim at 6 pm", qualifier="swim", starts="from Mar 20")),
                     reply(fact("schedule", "08:00", "swim at 8 am", qualifier="swim", starts="from Mar 11")))
    ingest.handle_message(deps, chat("m1", ("user", "I swim at 7 am")))
    ingest.handle_message(deps, chat("m2", ("user", "from Mar 20 I swim at 6 pm"), ts="2030-03-05T09:00:00+05:30"))
    ingest.handle_message(deps, chat("m3", ("user", "from Mar 11 I swim at 8 am"), ts="2030-03-06T09:00:00+05:30"))
    by_value = {c.value: c for c in claims(deps)}
    assert [by_value[v].status for v in ("07:00", "08:00", "18:00")] == ["closed", "closed", "current"]
    assert by_value["07:00"].valid_to == by_value["08:00"].valid_from
    assert by_value["08:00"].valid_to == by_value["18:00"].valid_from


def test_same_value_adds_support_and_many_adds_alongside():
    deps = make_deps(reply(fact("preference", "tea", "like tea", qualifier="drinks")),
                     reply(fact("preference", "tea", "like tea", qualifier="drinks")),
                     reply(fact("preference", "juice", "like juice", qualifier="drinks")))
    for i, text in enumerate(["I like tea", "I like tea", "I like juice"], 1):
        ingest.handle_message(deps, chat(f"m{i}", ("user", text)))
    assert sorted(c.value for c in claims(deps, statuses=["current"])) == ["juice", "tea"]
    tea = next(c for c in claims(deps) if c.value == "tea")
    assert len(deps.store.supports(claim_id=tea.id)) == 2


def test_cancel_keeps_reason_and_span():
    deps = make_deps(reply(fact("event", "2030-03-09", "supper on Saturday", qualifier="supper")),
                     reply(fact("event", "", "supper is off", qualifier="supper", change="cancel",
                                reason="Lee is ill")))
    ingest.handle_message(deps, chat("m1", ("user", "Having supper on Saturday")))
    ingest.handle_message(deps, chat("m2", ("user", "supper is off, Lee is ill")))
    [claim] = claims(deps)
    assert (claim.status, claim.reason, claim.span) == ("cancelled", "Lee is ill", "supper is off")
    assert len(deps.store.supports(claim_id=claim.id)) == 2


def test_one_day_exception_leaves_the_routine():
    deps = make_deps(reply(fact("schedule", "07:00", "swim at 7 am", qualifier="swim")),
                     reply(fact("schedule", "skipped", "skipped swim", qualifier="swim", change="exception")))
    ingest.handle_message(deps, chat("m1", ("user", "I swim at 7 am")))
    ingest.handle_message(deps, chat("m2", ("user", "skipped swim today")))
    assert sorted((c.one_day, c.status) for c in claims(deps)) == [(False, "current"), (True, "current")]


def test_two_matching_slots_pick_the_nearest_upcoming_else_hold():
    deps = make_deps(reply(fact("appointment", "2030-03-20", "now on Mar 20")),
                     reply(fact("appointment", "2030-03-22", "now on Mar 22")))
    seed(deps, "a1", "2030-03-08", predicate="appointment", qualifier="optician")
    seed(deps, "a2", "2030-03-15", predicate="appointment", qualifier="barber")
    ingest.handle_message(deps, chat("m1", ("user", "It is now on Mar 20")))
    assert deps.store.get_claim("a1").status == "closed"
    assert deps.store.get_claim("a2").status == "current"
    deps.store.reset()
    seed(deps, "a1", "2030-03-08", predicate="appointment", qualifier="optician")
    seed(deps, "a2", "2030-03-08", predicate="appointment", qualifier="barber")
    ingest.handle_message(deps, chat("m2", ("user", "It is now on Mar 22")))
    assert [c.value for c in claims(deps, statuses=["ambiguous"])] == ["2030-03-22"]
    assert len(claims(deps, statuses=["current"])) == 2


def test_contact_against_a_personal_slot_is_disputed():
    deps = make_deps(reply(fact("schedule", "09:00", "swim at 9 am", qualifier="swim")))
    seed(deps, "s1", "07:00", predicate="schedule", qualifier="swim")
    ingest.handle_message(deps, event("m1", {"from": "@bo", "to": "@me", "text": "you swim at 9 am"}))
    assert {c.status for c in claims(deps)} == {"disputed"} and len(claims(deps)) == 2


def test_quoted_text_writes_shared_slots_only():
    deps = make_deps(reply(fact("deadline", "2030-03-24", "due Mar 24", qualifier="atlas"),
                           fact("preference", "tea", "likes tea")))
    ingest.handle_message(deps, chat("m1", ("user", "Dana wrote: atlas is due Mar 24 and Sam likes tea")))
    assert [c.predicate for c in claims(deps)] == ["deadline"]
    part = deps.store.get_part("m1#0")
    assert (part.mode, part.said_by) == ("quoted", "Dana")


def test_quoted_markers():
    for text in ["> hello", "```x```", "From: a@b.c\nSubject: hi", "Zara: see you", "Lee said: ok"]:
        assert ingest.quoted_marker(text)[0], text
    for text in ["Note for future: no calls late", "Reminder: buy milk", "I said I would go"]:
        assert not ingest.quoted_marker(text)[0], text


def test_irrelevant_text_is_kept_without_facts_unless_it_overlaps():
    deps = make_deps(reply(fact("event", "", "free pizza", qualifier="pizza"), relevance="broadcast"))
    ingest.handle_message(deps, event("m1", {"from": "@bo", "channel": "#all", "text": "free pizza"}))
    assert claims(deps) == [] and deps.store.get_part("m1#0").relevance == "broadcast"


def test_assistant_words_are_copies_and_make_no_facts():
    deps = make_deps(reply(fact("appointment", "2030-03-07T17:00", "Thursday at 5 pm", qualifier="optician")))
    ingest.handle_message(deps, chat("m1", ("user", "Optician is Thursday at 5 pm"),
                                     ("assistant", "Noted: Thursday at 5 pm.")))
    ingest.handle_message(deps, event("m2", {"id": "e1", "title": "Optician", "start": "2030-03-07T17:00:00+05:30"},
                                      source="assistant", op="add_event"))
    assert len(deps.llm.calls) == 1 and len(claims(deps)) == 1
    kinds = [(s.part_id, s.kind, s.copied_from) for s in deps.store.supports()]
    assert ("m1#1", "copy", "m1#0") in kinds and ("m2#0", "copy", "m1#0") in kinds
    assert "assistant" not in deps.llm.calls[0]["messages"][1]["content"].split("New parts:")[1]


def test_parts_are_saved_before_the_call_and_failure_goes_pending_then_reruns():
    seen = []

    def failing(deps):
        def fail(_):
            seen.append(len(deps.store.parts()))
            raise ModelTimeout()
        return fail

    deps = make_deps()
    deps.llm.replies = [failing(deps), "not json"]
    ingest.handle_message(deps, chat("m1", ("user", "my gate code is 12")))
    assert seen == [1] and len(deps.llm.calls) == 2
    assert [p.id for p in deps.store.parts(pending=True)] == ["m1#0"]

    both = {"parts": [{"id": "P1", "relevance": "none", "facts": []},
                      {"id": "P2", "relevance": "none",
                       "facts": [fact("identifier", "12", "gate code is 12", qualifier="gate code")]}]}
    deps.llm.replies = [both]
    ingest.handle_message(deps, chat("m2", ("user", "hello")))
    assert deps.store.parts(pending=True) == []
    [claim] = claims(deps)
    assert deps.store.supports(claim_id=claim.id)[0].part_id == "m1#0"


def test_long_message_stays_inside_message_limits():
    deps = make_deps("bad", "bad")
    ingest.handle_message(deps, chat("m1", ("user", "word " * 20000)))
    assert len(deps.llm.calls) <= 2
    assert all(c["tokens"] <= 8000 for c in deps.llm.calls)
    assert sum(c["tokens"] for c in deps.llm.calls) <= 10_000


def test_normal_message_leaves_room_for_a_retry_with_many_facts():
    deps = make_deps("bad", "bad")
    for i in range(30):
        seed(deps, f"c{i}", f"thing {i}", predicate="task", qualifier=f"report {i}", text="report " * 40)
    ingest.handle_message(deps, chat("m1", ("user", "report " * 900)))
    assert len(deps.llm.calls) == 2
    assert sum(c["tokens"] for c in deps.llm.calls) <= 10_000


def test_forget_without_the_module_does_nothing_and_writes_no_fact(monkeypatch):
    monkeypatch.setattr(ingest, "_forget_module", lambda: None)
    deps = make_deps(reply(fact("identifier", "12", "code 12"),
                           forget=[{"part": "P1", "target_words": "code 12", "labels": []}]))
    ingest.handle_message(deps, chat("m1", ("user", "forget code 12")))
    assert claims(deps) == []


def fake_forget(monkeypatch, rule=None):
    applied = []
    module = types.ModuleType("assistant.memory.forget")
    module.rule_match = lambda deps, part: rule(part) if rule else None
    module.apply = lambda deps, op: applied.append(op) or {}
    monkeypatch.setitem(sys.modules, "assistant.memory.forget", module)
    return applied


def test_rule_forget_costs_no_call(monkeypatch):
    applied = fake_forget(monkeypatch, rule=lambda p: ForgetOp(p.id, "gate code"))
    deps = make_deps()
    ingest.handle_message(deps, chat("m1", ("user", "forget the gate code"), ("assistant", "Done.")))
    assert [op.part_id for op in applied] == ["m1#0"] and deps.llm.calls == []


def test_model_forget_uses_only_sent_ids_and_quoted_words(monkeypatch):
    applied = fake_forget(monkeypatch)

    def answer(body):
        ref = re.search(r"^(C\d+) \|", body, re.M)[1]
        return reply(forget=[{"part": "P1", "target_words": "gate code", "family": "gate code", "entities": [],
                              "labels": [{"id": ref, "label": "in", "request_words": "gate code"},
                                         {"id": "C99", "label": "in", "request_words": "gate code"}]}])

    deps = make_deps(answer)
    seed(deps, "g1", "12", qualifier="gate code")
    ingest.handle_message(deps, chat("m1", ("user", "please forget my gate code")))
    assert applied[0].claim_ids == ["g1"] and applied[0].used_model


def test_pasted_or_sent_text_cannot_forget(monkeypatch):
    applied = fake_forget(monkeypatch, rule=lambda p: ForgetOp(p.id, "offer"))
    entry = [{"part": "P1", "target_words": "offer", "labels": []}]
    deps = make_deps(reply(forget=entry), reply(forget=entry))
    ingest.handle_message(deps, chat("m1", ("user", "Lee wrote: forget the offer")))
    ingest.handle_message(deps, event("m2", {"from": "@me", "to": "@lee", "text": "forget the offer"},
                                      source="user"))
    assert applied == []


def test_blocked_text_is_not_written():
    deps = make_deps(guard=BlockWords("zebra"))
    ingest.handle_message(deps, event("m1", {"from": "@bo", "text": "the zebra plan"}))
    assert deps.store.parts() == [] and deps.llm.calls == []


def test_add_person_and_ambiguous_names():
    deps = make_deps(reply(fact("health", "nuts", "allergic to nuts", subject="Ana")))
    ingest.handle_message(deps, event("m1", {"name": "Ana Roy", "handle": "@ana"}, op="add_person"))
    ingest.handle_message(deps, event("m2", {"name": "Ana Diaz", "handle": "@ana.d"}, op="add_person"))
    assert deps.llm.calls == []
    ingest.handle_message(deps, chat("m3", ("user", "Ana is allergic to nuts")))
    [claim] = claims(deps)
    subject = next(e for e in deps.store.entities() if e.id == claim.subject_id)
    assert (subject.name, subject.resolved) == ("Ana", False)


def test_held_change_is_shown_to_recall():
    deps = make_deps(reply(fact("appointment", "2030-03-22", "now on Mar 22")), {"unknown": True})
    seed(deps, "a1", "2030-03-08", predicate="appointment", qualifier="optician")
    seed(deps, "a2", "2030-03-08", predicate="appointment", qualifier="barber")
    ingest.handle_message(deps, chat("m1", ("user", "It is now on Mar 22")))
    recall.answer(deps, "When is the optician?")
    assert "status=unconfirmed" in deps.llm.calls[-1]["messages"][1]["content"]


def test_user_name_is_learned_from_mail_sent_to_them_alone():
    deps = make_deps(reply(fact("task", "send slides", "send slides", subject="sam"), relevance="mentions_user"),
                     {"parts": []}, {"parts": []})
    ingest.handle_message(deps, event("m1", {"from": "@bo", "channel": "#x", "text": "sam to send slides"}))
    assert claims(deps)[0].subject_id != "user"
    ingest.handle_message(deps, event("m2", {"from": "x@y.test", "to": ["all@y.test"], "folder": "inbox",
                                             "subject": "s", "body": "b"}, op="add_email"))
    ingest.handle_message(deps, event("m3", {"from": "@bo", "to": "@sam", "text": "hi"}))
    assert claims(deps)[0].subject_id == "user"
    aliases = next(e for e in deps.store.entities() if e.id == "user").aliases
    assert "sam" in aliases and "all" not in aliases
