"""Forget with the real SQLite store (keyword search only) and the real recorder. All data is made up."""
import pytest

from assistant import context
from assistant.contracts import Claim, Deps, Entity, ForgetOp, Part, Support
from assistant.memory import forget, ingest
from assistant.memory.guard import ForgetGuard
from assistant.memory.store import SqliteStore
from observability.recorder import JsonlRecorder
from m12_fakes import FakeLLM

TS = "2030-03-04T09:00:00+05:30"


@pytest.fixture
def deps(tmp_path):
    store = SqliteStore(embedder=None)
    return Deps(store=store, llm=FakeLLM(), recorder=JsonlRecorder(tmp_path, enabled=True, content="full"),
                guard=ForgetGuard(store))


def add_part(deps, part_id, text, *, said_by="user", mode="direct", channel="chat", source="chat"):
    deps.store.add_part(Part(id=part_id, message_id=part_id.split("#")[0], ts=TS, said_by=said_by, mode=mode,
                             text=text, channel=channel, source=source))


def seed(deps, claim_id, text, value, *, family, qualifier="", predicate="attribute", subject="user",
         status="current", valid_from=TS, part_text=None):
    part_id = f"m-{claim_id}#0"
    add_part(deps, part_id, part_text or text)
    deps.store.add_claim(Claim(id=claim_id, subject_id=subject, predicate=predicate, qualifier=qualifier,
                               value=value, span=part_text or text, origin="stated", status=status,
                               valid_from=valid_from, observed_at=valid_from, family=family, text=text))
    deps.store.add_support(Support(claim_id, part_id, "root"))
    return part_id


def ask(deps, text, part_id="req#0", **kwargs):
    add_part(deps, part_id, text, **kwargs)
    return deps.store.get_part(part_id)


def world(deps):
    seed(deps, "c1", "The Quillon offer pays 91 lakh", "91 lakh", family="quillon offer", qualifier="quillon offer")
    seed(deps, "c2", "The parking slot is B17", "B17", family="parking", qualifier="parking slot",
         predicate="identifier")
    root = "m-c1#0"
    add_part(deps, "m-copy#1", "Noted: the Quillon offer is 91 lakh.", said_by="assistant", source="assistant")
    deps.store.add_support(Support("c1", "m-copy#1", "copy", copied_from=root))
    add_part(deps, "m-other#0", "Ravi: did you hear back on the Quillon offer?", said_by="Ravi", mode="quoted")


def texts(deps):
    return " | ".join([p.text for p in deps.store.parts()] + [c.text for c in deps.store.claims()])


def test_rule_forget_cleans_store_and_traces_and_keeps_unrelated_fact(deps):
    world(deps)
    deps.recorder.llm_call({"purpose": "extract", "input": "Quillon offer 91 lakh"},
                           ["c1"])
    deps.recorder.flush()
    assert deps.recorder.scan_traces(["quillon offer"])
    with context.request("message", "req"):
        op = forget.rule_match(deps, ask(deps, "Forget what I told you about the Quillon offer."))
        assert op and not op.used_model and op.claim_ids == ["c1"]
        result = forget.apply(deps, op)
        assert not context.current().text_allowed
    assert result["clean"] and result["claims"] == 1 and result["parts"] == 4
    assert deps.store.scan_text(["quillon", "91 lakh"]) == []
    assert deps.recorder.scan_traces(["quillon offer", "91 lakh"]) == []
    assert [c.id for c in deps.store.claims()] == ["c2"]
    assert deps.store.get_part("m-c2#0") and deps.store.supports(claim_id="c2")
    assert deps.store.search("parking slot", kinds=("claim",))[0].id == "c2"
    assert not deps.guard.blocks_text("The parking slot is B17")
    assert deps.guard.blocks_text("Any news from Quillon?")
    assert deps.guard.blocks_text("it was 91 lakh")
    [stone] = deps.store.tombstones()
    assert all(len(h) == 64 for h in stone.term_hashes + stone.value_hashes + stone.families)
    assert deps.llm.calls == []


@pytest.mark.parametrize("kwargs", [{"said_by": "Ravi", "mode": "quoted"}, {"said_by": "assistant"},
                                    {"mode": "quoted"}, {"channel": "event"}])
def test_only_a_user_direct_chat_part_can_forget(deps, kwargs):
    world(deps)
    part = ask(deps, "Forget about the Quillon offer", **kwargs)
    assert forget.rule_match(deps, part) is None
    assert forget.apply(deps, ForgetOp(part_id=part.id, target_words="Quillon offer", claim_ids=["c1"])) == \
        {"applied": False}
    assert deps.store.get_claim("c1")


@pytest.mark.parametrize("text", ["Don't forget about the Quillon offer", "Forget to call the Quillon offer desk",
                                  "Scrap that other thing", "Forget it", "Forget about the offer I like",
                                  "Forget the Quillon offer, and move swimming to 6"])
def test_rule_leaves_unclear_requests_to_the_model(deps, text):
    world(deps)
    assert forget.rule_match(deps, ask(deps, text)) is None


def test_rule_stops_when_a_standing_rule_is_a_candidate(deps):
    world(deps)
    seed(deps, "r1", "Never mention the Quillon offer at night", "", family="quillon offer",
         predicate="standing_rule")
    assert forget.rule_match(deps, ask(deps, "Forget the Quillon offer")) is None


def test_zero_calls_through_ingest(deps):
    world(deps)
    ingest.handle_message(deps, {"id": "m9", "ts": TS, "type": "chat",
                                 "turns": [{"role": "user", "content": "Please forget about the Quillon offer"}]})
    assert deps.llm.calls == [] and deps.store.get_claim("c1") is None


def test_change_word_removes_only_the_newer_version(deps):
    seed(deps, "old", "Swimming is at 7 am", "07:00", family="swimming", qualifier="swimming",
         predicate="schedule", status="closed")
    seed(deps, "new", "Swimming is at 6 pm", "18:00", family="swimming", qualifier="swimming",
         predicate="schedule", valid_from="2030-03-10T00:00:00+05:30")
    part = ask(deps, "forget the swimming change")
    result = forget.apply(deps, ForgetOp(part_id=part.id, target_words="the swimming change", family="swimming",
                                         claim_ids=["old", "new"], used_model=True))
    assert result["clean"]
    assert [(c.id, c.status) for c in deps.store.claims()] == [("old", "closed")]
    assert deps.store.get_part("m-old#0") and not deps.store.get_part("m-new#0")
    assert not deps.guard.blocks_claim(deps.store.get_claim("old"))


def test_thing_itself_takes_all_versions(deps):
    for claim_id, value, status in (("old", "07:00", "closed"), ("new", "18:00", "current")):
        seed(deps, claim_id, f"Fencing is at {value}", value, family="fencing", qualifier="fencing",
             predicate="schedule", status=status)
    part = ask(deps, "drop everything on fencing from memory")
    forget.apply(deps, ForgetOp(part_id=part.id, target_words="fencing", family="fencing", claim_ids=["new"]))
    assert deps.store.claims() == []


def test_entity_alone_keeps_standing_rules(deps):
    deps.store.upsert_entity(Entity("p1", "Tarun", []))
    seed(deps, "a", "Tarun is moving to Oslo", "Oslo", family="move", subject="p1")
    seed(deps, "b", "Never message Tarun after 9 pm", "", family="messaging", predicate="standing_rule", subject="p1")
    seed(deps, "k", "The gate code is 5521", "5521", family="gate", qualifier="gate", predicate="identifier")
    part = ask(deps, "forget Tarun")
    result = forget.apply(deps, ForgetOp(part_id=part.id, target_words="Tarun", entities=["Tarun"]))
    assert result["clean"]
    assert sorted(c.id for c in deps.store.claims()) == ["b", "k"]
    assert deps.store.entities("Tarun") and "Oslo" not in texts(deps)


def test_possessive_takes_family_and_subject_never_the_whole_entity(deps):
    deps.store.upsert_entity(Entity("p1", "Meera", []))
    seed(deps, "g", "Meera's gift is a blue kettle", "blue kettle", family="gift", subject="p1")
    seed(deps, "j", "Meera works at the harbour", "harbour", family="work", subject="p1")
    seed(deps, "o", "Dad's gift is a radio", "radio", family="gift")
    part = ask(deps, "forget Meera's gift")
    result = forget.apply(deps, ForgetOp(part_id=part.id, target_words="Meera's gift", family="gift",
                                         entities=["Meera"], claim_ids=["g"]))
    assert result["clean"]
    assert sorted(c.id for c in deps.store.claims()) == ["j", "o"]
    assert deps.store.entities("Meera") and "kettle" not in texts(deps)
    assert not deps.guard.blocks_claim(deps.store.get_claim("j"))


def test_deleted_root_takes_its_copy_and_the_facts_it_alone_supports(deps):
    seed(deps, "a", "The Orvex deal is signed", "signed", family="orvex deal")
    deps.store.add_claim(Claim(id="d", subject_id="user", predicate="task", qualifier="x", value="", span="",
                               origin="stated", status="current", valid_from=TS, text="Book a dinner"))
    deps.store.add_support(Support("d", "m-a#0", "root"))
    part = ask(deps, "forget the Orvex deal")
    forget.apply(deps, ForgetOp(part_id=part.id, target_words="the Orvex deal", claim_ids=["a"]))
    assert deps.store.claims() == [] and deps.store.parts() == []


def test_quarantine_when_the_scan_never_comes_clean(deps, monkeypatch):
    world(deps)
    monkeypatch.setattr(deps.store, "delete_claims", lambda ids: None)
    part = ask(deps, "forget the Quillon offer")
    result = forget.apply(deps, ForgetOp(part_id=part.id, target_words="Quillon offer", claim_ids=["c1"]))
    assert not result["clean"] and result["passes"] == 3 and result["quarantined"] == 1
    assert deps.store.get_claim("c1").status == "quarantined"
    assert deps.guard.blocks_text("91 lakh")
    assert all(h.id != "c1" for h in deps.store.search("Quillon offer"))


def test_new_direct_statement_lifts_only_its_own_terms_in_its_family(deps):
    world(deps)
    forget.apply(deps, forget.rule_match(deps, ask(deps, "forget the Quillon offer")))
    said = ask(deps, "I have a new Quillon offer", "n#0")
    assert not deps.guard.lift(said, span="new Quillon offer", family="gardening")       # another family
    other = ask(deps, "Quillon offer", "x#0", said_by="Ravi", mode="quoted")
    assert not deps.guard.lift(other, span="Quillon offer", family="quillon offer")      # not the user
    assert deps.guard.blocks_text("Quillon")
    assert deps.guard.lift(said, span="new Quillon offer", family="quillon offer")
    assert not deps.guard.blocks_text("the Quillon offer")
    assert deps.guard.blocks_text("it pays 91 lakh")                                    # old detail stays


def test_lift_lets_the_restated_fact_be_stored_through_ingest(deps):
    world(deps)
    forget.apply(deps, forget.rule_match(deps, ask(deps, "forget the Quillon offer")))
    deps.llm.replies.append({"parts": [{"id": "P1", "relevance": "to_user", "mode": "direct", "facts": [
        {"subject": "user", "predicate": "attribute", "qualifier": "quillon offer", "value": "open again",
         "span": "the Quillon offer is open again", "change": "set", "family": "quillon offer",
         "text": "The Quillon offer is open again"}]}], "forget": []})
    ingest.handle_message(deps, {"id": "m5", "ts": TS, "type": "chat",
                                 "turns": [{"role": "user", "content": "Good news, the Quillon offer is open again"}]})
    assert "The Quillon offer is open again" in [c.text for c in deps.store.claims()]
    assert deps.guard.blocks_text("91 lakh")


# ------------------------------------------------------------------ real-run reply shapes ----
REQUEST = "Actually scrap what I told you about the sponsorship. Please don't hold on to that anywhere."


def chat(message_id, text):
    return {"id": message_id, "ts": TS, "type": "chat",
            "turns": [{"role": "user", "content": text}, {"role": "assistant", "content": "Understood."}]}


def secret_world(deps):
    """A message that carries a confidentiality note: one fact and one standing rule on the same part."""
    text = "I have been weighing a sponsorship from Vellmar. Please keep it between us."
    seed(deps, "s1", "The user is weighing a sponsorship from Vellmar", "weighing a sponsorship from Vellmar",
         family="sponsorship", qualifier="sponsorship from Vellmar", predicate="plan", part_text=text)
    deps.store.add_claim(Claim(id="s2", subject_id="user", predicate="standing_rule",
                               qualifier="sponsorship from Vellmar", value="keep it between us", span="keep it between us",
                               origin="stated", status="current", valid_from=TS, family="confidentiality",
                               text="The user asked to keep the Vellmar sponsorship between them."))
    deps.store.add_support(Support("s2", "m-s1#0", "root"))
    seed(deps, "k", "The bike lock code is 3381", "3381", family="bike", qualifier="bike lock", predicate="identifier")


def forget_entry(request, **extra):
    entry = {"part": "P1", "target_words": request.split("Actually ", 1)[-1].rstrip("."), "family": "sponsorship",
             "entities": ["Vellmar"],
             "labels": [{"id": c, "label": "in", "request_words": "sponsorship", "fact_words": "Vellmar"}
                        for c in ("C1", "C2", "C3")]}
    entry.update(extra)
    return entry


def model_reply(entry, shape):
    part = {"id": "P1", "relevance": "to_user", "mode": "direct", "facts": []}
    if shape == "top":
        return {"parts": [part], "forget": [entry]}
    nested = {k: v for k, v in entry.items() if not (shape == "nested_no_part" and k == "part")}
    part["forget"] = nested if shape == "nested_object" else [nested]
    return {"parts": [part], "forget": []}


def label_secrets(deps, entry, shape):
    """Label "in" whichever refs the prompt gave to the two sponsorship facts."""
    def reply(prompt):
        refs = [line.split(" | ")[0] for line in prompt.splitlines()
                if line.startswith("C") and "sponsorship" in line.lower()]
        entry["labels"] = [{"id": r, "label": "in", "request_words": "sponsorship", "fact_words": "x"} for r in refs]
        return model_reply(entry, shape)
    deps.llm.replies.append(reply)


@pytest.mark.parametrize("shape", ["top", "nested", "nested_object", "nested_no_part"])
def test_paraphrased_request_is_applied_wherever_the_model_puts_the_operation(deps, shape):
    secret_world(deps)
    label_secrets(deps, forget_entry(REQUEST), shape)
    ingest.handle_message(deps, chat("m7", REQUEST))
    assert [c.id for c in deps.store.claims()] == ["k"]
    assert deps.store.get_part("m-s1#0") is None
    assert deps.store.scan_text(["vellmar"]) == []
    assert deps.guard.blocks_text("Which firm was it, Vellmar?")


def test_whole_sentence_target_words_do_not_block_ordinary_words(deps):
    secret_world(deps)
    label_secrets(deps, forget_entry(REQUEST), "top")
    ingest.handle_message(deps, chat("m7", REQUEST))
    for ordinary in ("Please send the minutes", "Actually that works", "Do not hold the lift",
                     "Is there parking anywhere?", "Split it between the two of them"):
        assert not deps.guard.blocks_text(ordinary), ordinary


def test_target_phrase_is_read_out_of_a_whole_command_sentence(deps):
    secret_world(deps)
    add_part(deps, "m-loose#0", "Reminder to reread the sponsorship papers", said_by="Ravi", mode="quoted")
    request = "Actually forget what I told you about the sponsorship. Please don't keep that anywhere."
    label_secrets(deps, forget_entry(request), "nested")
    ingest.handle_message(deps, chat("m7", request))
    assert deps.store.get_part("m-loose#0") is None and deps.store.get_claim("k")
