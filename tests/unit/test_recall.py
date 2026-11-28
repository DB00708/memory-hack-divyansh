import re

from assistant.contracts import ModelTimeout, Part
from assistant.memory import recall
from assistant.memory.normalize import canonical, check_value
from m12_fakes import BlockWords, make_deps, person, seed


def ref_of(body, needle):
    for line in body.splitlines():
        if needle in line:
            return re.match(r"\[(\w+)\]", line)[1]
    raise AssertionError(f"{needle} not shown:\n{body}")


def say(needle, subject, predicate, value, text="Here it is"):
    return lambda body: {"statements": [{"text": text, "fact": ref_of(body, needle), "subject": subject,
                                         "predicate": predicate, "value": value}]}


def test_empty_memory_says_dont_know_without_a_call():
    deps = make_deps()
    assert recall.answer(deps, "What is my bike code?") == {"answer": "I don't know.", "evidence": []}
    assert deps.llm.calls == []


def test_slot_answer_with_evidence_inside_budget():
    deps = make_deps(say("value=88", "you", "identifier", "88", "Your bike code is 88"))
    seed(deps, "c1", "88", qualifier="bike code", text="Your bike code is 88")
    out = recall.answer(deps, "What is my bike code?")
    assert out["answer"] == "Your bike code is 88."
    assert out["evidence"] == [{"message_id": "msg-c1", "text": "Your bike code is 88"}]
    assert len(deps.llm.calls) == 1 and deps.llm.calls[0]["tokens"] <= recall.FIRST_CALL_TOKENS


def test_previous_value_is_labelled_previous():
    deps = make_deps(say("value=99", "you", "identifier", "99"))
    seed(deps, "c1", "88", qualifier="bike code", status="closed", valid_to="2030-03-05T09:00:00+05:30")
    seed(deps, "c2", "99", qualifier="bike code", ts="2030-03-05T09:00:00+05:30")
    recall.answer(deps, "What is my bike code?")
    body = deps.llm.calls[0]["messages"][1]["content"]
    assert "value=88 | status=previous" in body and "value=99 | status=current" in body
    assert body.index("value=99") < body.index("value=88")


def test_wrong_subject_is_repaired_from_the_reserve():
    deps = make_deps(say("value=peanuts", "you", "health", "peanuts", "You are allergic to peanuts"),
                     say("value=peanuts", "Zed", "health", "peanuts", "Zed is allergic to peanuts"))
    person(deps, "p1", "Zed")
    seed(deps, "c1", "peanuts", predicate="health", qualifier="allergy", subject="p1")
    out = recall.answer(deps, "Who has an allergy?")
    assert out["answer"] == "Zed is allergic to peanuts."
    assert deps.llm.calls[1]["tokens"] <= recall.REPAIR_TOKENS


def test_a_sentence_cannot_give_someone_elses_fact_to_the_user():
    wrong = say("value=peanuts", "Zed", "health", "peanuts", "You are allergic to peanuts")
    deps = make_deps(wrong, wrong)
    person(deps, "p1", "Zed")
    seed(deps, "c1", "peanuts", predicate="health", qualifier="allergy", subject="p1", text="Zed: peanut allergy")
    assert "You are allergic" not in recall.answer(deps, "Who has an allergy?")["answer"]


def test_both_fail_uses_template_only_on_the_slot():
    deps = make_deps(ModelTimeout(), "not json")
    seed(deps, "c1", "88", qualifier="bike code", text="Your bike code")
    assert "88" in recall.answer(deps, "What is my bike code?")["answer"]


def test_both_fail_on_open_path_says_dont_know():
    deps = make_deps(ModelTimeout(), ModelTimeout())
    seed(deps, "c1", "2030-03-06", predicate="deadline", qualifier="atlas")
    assert recall.answer(deps, "Anything important coming up?")["answer"] == "I don't know."


def test_digest_ranks_and_drops_facts_without_a_signal():
    deps = make_deps({"unknown": True, "statements": []})
    seed(deps, "c1", "88", qualifier="bike code")
    seed(deps, "c2", "send the report", predicate="task", qualifier="report")
    seed(deps, "c3", "2030-03-06", predicate="deadline", qualifier="atlas")
    seed(deps, "c4", "2030-04-30", predicate="event", qualifier="gala")
    assert recall.answer(deps, "Anything important this week?")["answer"] == "I don't know."
    body = deps.llm.calls[0]["messages"][1]["content"]
    assert body.index("atlas") < body.index("report")
    assert "bike" not in body and "gala" not in body


def test_inferred_and_blocked_facts_are_never_shown():
    deps = make_deps(guard=BlockWords("secretword"))
    seed(deps, "c1", "88", qualifier="bike code", origin="inferred", status="ambiguous", part_text="something else")
    seed(deps, "c2", "secretword", qualifier="gate code")
    assert recall.answer(deps, "What is my gate code?")["answer"] == "I don't know."
    assert deps.llm.calls == []


def test_join_follows_entity_links():
    deps = make_deps({"unknown": True})
    person(deps, "p1", "Lisbon")
    seed(deps, "c1", "2030-03-20", predicate="event", qualifier="reunion", text="Reunion in Lisbon")
    seed(deps, "c2", "ZZ 12", predicate="travel", qualifier="ticket", text="Ticket to Lisbon is ZZ 12")
    recall.answer(deps, "When is the reunion?")
    assert "ZZ 12" in deps.llm.calls[0]["messages"][1]["content"]


def test_slot_path_sees_later_text_on_the_slot():
    deps = make_deps({"unknown": True})
    seed(deps, "c1", "2030-03-08", predicate="appointment", qualifier="optician")
    deps.store.add_part(Part("m9#0", "m9", "2030-03-05T10:00:00+05:30", "assistant", "direct",
                             "Optician visit moved to the 11th", "chat"))
    recall.answer(deps, "When is the optician?")
    assert "moved to the 11th" in deps.llm.calls[0]["messages"][1]["content"]


def test_large_memory_stays_inside_the_call_budget():
    deps = make_deps({"unknown": True})
    for i in range(200):
        seed(deps, f"c{i}", f"item number {i} " + "detail " * 20, predicate="task", qualifier=f"job {i}")
    recall.answer(deps, "What is pending?")
    assert deps.llm.calls[0]["tokens"] <= recall.FIRST_CALL_TOKENS


def test_normaliser():
    ts = "2030-03-04T09:00:00+05:30"           # a Monday
    assert canonical("Mar 24", ts) == "2030-03-24"
    assert canonical("Friday 8th at 6:15 pm", ts) == "2030-03-08T18:15"
    assert canonical("on Thursday", ts) == "2030-03-07"
    assert canonical("tomorrow 7pm", ts) == "2030-03-05T19:00"
    assert check_value("2030-03-24", "due 24th March", ts) == (True, "2030-03-24")
    assert check_value("2030-03-25", "due 24th March", ts)[0] is False
    assert check_value("88", "code is 88", ts)[0] and not check_value("8", "code is 88", ts)[0]


def test_a_named_thing_does_not_hide_the_slot_the_question_asks_for():
    deps = make_deps(say("value=88", "you", "identifier", "88"), say("value=07:00", "you", "schedule", "07:00"))
    person(deps, "p1", "pool")                       # a common noun saved as an entity
    seed(deps, "c1", "88", qualifier="locker number")
    seed(deps, "c2", "07:00", predicate="schedule", qualifier="pool")
    assert recall.answer(deps, "What is my pool locker number?")["evidence"][0]["message_id"] == "msg-c1"
    assert recall.answer(deps, "What time do I go to the pool?")["evidence"][0]["message_id"] == "msg-c2"


def test_a_filler_word_does_not_outrank_a_named_title():
    deps = make_deps()
    person(deps, "p1", "Blue Harbor")
    show = seed(deps, "c1", "stopped", predicate="progress", qualifier="Blue Harbor")
    rule = seed(deps, "c2", "use the side door", predicate="standing_rule", qualifier="doors during painting")
    entities = {e.id: e for e in deps.store.entities()}
    assert recall.map_question("Should I play Blue Harbor during dinner?", [show, rule], entities) == [
        ("user", "progress", "blue harbor")]


def test_one_word_of_a_topic_name_does_not_pick_a_slot():
    deps = make_deps()
    claim = seed(deps, "c1", "2030-03-24", predicate="deadline", qualifier="atlas", family="office deadline")
    assert recall.map_question("Did someone at the office ask for help?", [claim], {}) == []


def test_value_is_checked_at_its_own_grain():
    ts = "2030-03-04T09:00:00+05:30"
    assert check_value("19:00", "from next week I swim at 7 pm", ts) == (True, "19:00")
    assert check_value("2030-03-08", "Friday at 6 pm", ts) == (True, "2030-03-08")
    assert check_value("18:00", "from next week I swim at 7 pm", ts)[0] is False


def test_a_time_without_am_or_pm_accepts_either_half_of_the_day():
    ts = "2030-03-04T09:00:00+05:30"
    assert check_value("2030-03-07T19:30", "game thursday 7:30", ts)[0]
    assert check_value("07:30", "game at 7:30", ts)[0]
    assert not check_value("19:30", "call at 7:30 am", ts)[0]
