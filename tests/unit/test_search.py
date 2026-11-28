"""Search tests. No network: a fake embedder, plus the real model only if it is already saved."""
import logging
from pathlib import Path

import pytest

from assistant.contracts import Claim, Part
from assistant.memory import search as hybrid
from assistant.memory.store import SqliteStore


class TopicEmbedder:
    """Fake meaning search: words of one topic share a direction."""

    TOPICS = (("car", "automobile", "vehicle", "garage"),
              ("doctor", "physician", "clinic"),
              ("holiday", "vacation", "beach"))

    def embed_query(self, text):
        words = text.casefold().split()
        return [float(sum(w in topic for w in words)) for topic in self.TOPICS] + [0.01]

    def embed(self, texts):
        return [self.embed_query(t) for t in texts]


class BrokenEmbedder:
    def embed(self, texts):
        raise RuntimeError("secret words must not reach the log: " + " ".join(texts))

    embed_query = embed


def part(pid, text):
    return Part(id=pid, message_id=pid, ts="2030-01-01T10:00:00+00:00", said_by="user",
                mode="direct", text=text, channel="chat")


def claim(cid, text, predicate="note"):
    return Claim(id=cid, subject_id="e1", predicate=predicate, qualifier="", value="", span="",
                 origin="stated", status="current", valid_from="2030-01-01T10:00:00+00:00",
                 text=text)


def filled(embedder):
    store = SqliteStore(embedder=embedder)
    store.add_part(part("p1", "the automobile is parked in the garage"))
    store.add_part(part("p2", "the physician runs a small clinic"))
    store.add_claim(claim("c1", "Beach vacation booked", predicate="travel_plan"))
    return store


def test_meaning_search_finds_what_keywords_miss():
    assert filled(None).search("car") == []
    assert filled(TopicEmbedder()).search("car")[0].id == "p1"


def test_keyword_search_stems_and_reads_the_predicate():
    store = filled(None)
    assert [h.id for h in store.search("parking")] == ["p1"]
    assert [h.id for h in store.search("travel plans")] == ["c1"]


def test_both_lists_agree_ranks_first():
    hits = filled(TopicEmbedder()).search("physician clinic")
    assert hits[0].id == "p2" and hits[0].kind == "part"
    assert hits[0].score > hits[1].score


def test_kinds_and_k():
    store = filled(TopicEmbedder())
    assert {h.kind for h in store.search("holiday", kinds=("claim",))} == {"claim"}
    assert {h.kind for h in store.search("holiday", kinds=("part",))} == {"part"}
    assert len(store.search("holiday", k=1)) == 1
    assert store.search("holiday", k=0) == [] and store.search("   ") == []
    assert store.search("holiday", kinds=()) == []


@pytest.mark.parametrize("query", ['"unbalanced', "AND OR NOT", "a*b:(c)", "NEAR(x y)",
                                   "'; DROP TABLE parts; --", "???", "the of is"])
def test_any_query_text_is_safe(query):
    filled(None).search(query)


def test_broken_embedder_falls_back_without_logging_text(caplog):
    with caplog.at_level(logging.WARNING):
        store = filled(BrokenEmbedder())
        assert [h.id for h in store.search("garage")] == ["p1"]
    assert "keyword only" in caplog.text
    assert "garage" not in caplog.text and "secret words" not in caplog.text


def test_missing_model_means_keyword_only_and_says_so(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    monkeypatch.setenv("MEMENTO_MODEL_DIR", str(tmp_path / "empty"))
    monkeypatch.setattr(hybrid, "_cache", {})
    with caplog.at_level(logging.WARNING):
        store = SqliteStore()
    assert "KEYWORD ONLY" in caplog.text
    store.add_part(part("p1", "garage door"))
    assert [h.id for h in store.search("garage")] == ["p1"]


def test_build_script_and_runtime_use_the_same_folder():
    script = (Path(__file__).parents[2] / "build.sh").read_bytes()
    assert b"\r\n" not in script
    assert f"MEMENTO_MODEL_DIR:-{hybrid.DEFAULT_MODEL_DIR}}}".encode() in script
    assert hybrid.MODEL_NAME.encode() in script


def test_real_model_when_saved():
    embedder = hybrid.load_embedder()
    if embedder is None:
        pytest.skip("bge-small is not saved on this machine (run build.sh)")
    store = filled(embedder)
    assert store.search("Where did I leave my car?", k=1)[0].id == "p1"
