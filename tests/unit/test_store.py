"""Store tests with made-up data and a fake embedder."""
import threading
from dataclasses import replace

import pytest

from assistant.contracts import Claim, Entity, Part, Support, Tombstone
from assistant.memory.store import SqliteStore


class FakeEmbedder:
    """Bag of letters pairs. Deterministic, offline."""

    def embed_query(self, text):
        vector = [0.0] * 64
        clean = text.casefold()
        for a, b in zip(clean, clean[1:]):
            vector[(ord(a) * 31 + ord(b)) % 64] += 1.0
        return vector

    def embed(self, texts):
        return [self.embed_query(t) for t in texts]


def part(pid, text, **kw):
    base = dict(id=pid, message_id=pid.split("#")[0], ts="2030-01-01T10:00:00+00:00",
                said_by="user", mode="direct", text=text, channel="chat")
    return Part(**{**base, **kw})


def claim(cid, text, **kw):
    base = dict(id=cid, subject_id="e1", predicate="deadline", qualifier="atlas", value=text,
                span=text, origin="stated", status="current",
                valid_from="2030-01-01T10:00:00+00:00", text=text)
    return Claim(**{**base, **kw})


@pytest.fixture(params=["meaning", "keyword"])
def store(request):
    return SqliteStore(embedder=FakeEmbedder() if request.param == "meaning" else None)


SECRET = "zanzibar"
SECRET_TEXT = "My cousin Quillon moved to Zanzibar on the ferry"


def fill(store):
    store.add_part(part("a#0", SECRET_TEXT, data={"note": {"city": "Zanzibar"}}))
    store.add_part(part("b#0", "The weekly report is due Friday"))
    store.add_claim(claim("c1", "Quillon lives in Zanzibar", family="home", qualifier="quillon",
                          predicate="residence", reason="moved to Zanzibar"))
    store.add_claim(claim("c2", "The report is due Friday"))
    store.add_support(Support("c1", "a#0", "root"))
    store.add_support(Support("c2", "b#0", "root"))


def test_round_trip_and_filters(store):
    fill(store)
    assert store.get_part("a#0").data == {"note": {"city": "Zanzibar"}}
    assert store.get_part("nope") is None
    assert [p.id for p in store.parts()] == ["a#0", "b#0"]
    assert [p.id for p in store.parts(message_id="b")] == ["b#0"]
    assert store.parts(pending=True) == []
    changed = replace(store.get_part("b#0"), pending=True)
    store.update_part(changed)
    assert store.parts(pending=True) == [changed]
    assert store.get_claim("c2") == claim("c2", "The report is due Friday")
    assert [c.id for c in store.claims(family="home")] == ["c1"]
    assert [c.id for c in store.claims(subject_id="e1", predicate="deadline",
                                       qualifier="atlas", statuses=["current"])] == ["c2"]
    assert store.claims(statuses=[]) == []
    store.update_claim(replace(store.get_claim("c2"), status="closed", one_day=True))
    assert store.get_claim("c2").status == "closed" and store.get_claim("c2").one_day
    assert [c.id for c in store.claims()] == ["c1", "c2"]


def test_update_of_missing_row_never_creates_it(store):
    with pytest.raises(KeyError):
        store.update_part(part("x#0", "ghost"))
    with pytest.raises(KeyError):
        store.update_claim(claim("cx", "ghost"))
    assert store.parts() == [] and store.claims() == []


def test_supports_and_copied_from(store):
    store.add_support(Support("c1", "a#0", "root"))
    store.add_support(Support("c1", "r#1", "copy", copied_from="a#0"))
    assert [s.part_id for s in store.supports(copied_from="a#0")] == ["r#1"]
    assert len(store.supports(claim_id="c1")) == 2
    store.delete_supports()
    assert len(store.supports()) == 2
    store.delete_parts(["a#0"])
    assert [s.part_id for s in store.supports()] == ["r#1"]  # copy stays findable
    store.delete_supports(claim_id="c1", part_id="r#1")
    assert store.supports() == []


def test_entities_tombstones_actions_and_reset(store):
    store.upsert_entity(Entity("e1", "Quillon Vey", ["Quill"]))
    assert store.entities("quill")[0].id == "e1"
    assert store.entities("  quillon   VEY ")[0].id == "e1"
    assert store.entities("Quil") == []
    store.add_tombstone(Tombstone("t1", "2030-01-02T00:00:00+00:00", {"parts": 1}, ["ab12"]))
    assert store.tombstones()[0].term_hashes == ["ab12"]
    store.add_action({"tool": "send", "body": "hello"})
    assert store.actions() == [{"tool": "send", "body": "hello"}]
    fill(store)
    store.reset()
    assert (store.parts(), store.claims(), store.supports(), store.entities(),
            store.tombstones(), store.actions()) == ([], [], [], [], [], [])
    assert store.scan_text(["zanzibar", "quillon", "hello"]) == []
    assert store.search("report") == []


def test_scan_finds_every_place(store):
    fill(store)
    store.upsert_entity(Entity("e9", "Quillon", ["the Zanzibar cousin"]))
    store.add_action({"args": {"body": 'say "hi"\nfrom ZANZIBAR'}})
    tables = {table for table, _ in store.scan_text([SECRET])}
    assert tables == {"parts", "claims", "entities", "search_fts", "actions"}
    assert store.scan_text(['"hi" from zanzibar'])  # escapes and line breaks do not hide text
    assert store.scan_text(["", "  "]) == []


def forget_all(store):
    store.delete_parts(["a#0"])
    store.delete_claims(["c1"])


def test_after_delete_scan_and_search_find_nothing(store):
    fill(store)
    store.upsert_entity(Entity("e9", "Zanzibar"))
    store.add_action({"body": "flight to Zanzibar"})
    assert {h.id for h in store.search("Zanzibar")} >= {"a#0", "c1"}
    forget_all(store)
    store.delete_entities(["e9"])
    assert store.delete_actions([SECRET]) == 1
    assert store.scan_text([SECRET, "Quillon", SECRET_TEXT]) == []
    assert not {h.id for h in store.search("Zanzibar")} & {"a#0", "c1"}
    assert not {h.id for h in store.search(SECRET_TEXT)} & {"a#0", "c1"}
    assert [s.claim_id for s in store.supports()] == ["c2"]
    vectors = store._db.execute("SELECT ref_id FROM vectors").fetchall()
    assert {row[0] for row in vectors} <= {"b#0", "c2"}


def test_search_returns_nothing_when_only_the_deleted_text_existed(store):
    store.add_part(part("a#0", SECRET_TEXT))
    assert store.search("zanzibar ferry")
    store.delete_parts(["a#0"])
    assert store.search("zanzibar ferry") == []


@pytest.mark.parametrize("meaning", [True, False])
def test_no_deleted_bytes_left_in_the_file(tmp_path, meaning):
    path = tmp_path / "memory.db"
    store = SqliteStore(str(path), embedder=FakeEmbedder() if meaning else None)
    # Enough rows to fill many pages and several FTS index segments.
    for i in range(300):
        store.add_part(part(f"n{i}#0", f"filler note number {i} about the garden " * 5))
    fill(store)
    for i in range(300, 400):
        store.add_part(part(f"n{i}#0", f"filler note number {i} about the garden " * 5))
    assert b"zanzibar" in path.read_bytes().lower()
    forget_all(store)
    store.delete_parts([f"n{i}#0" for i in range(0, 200, 2)])
    for needle in (b"zanzibar", b"quillon"):  # also the lowercase FTS index terms
        for file in tmp_path.iterdir():
            assert needle not in file.read_bytes().lower()
    assert store._db.execute("PRAGMA freelist_count").fetchone()[0] == 0
    store.close()


def test_replaced_text_leaves_no_bytes(tmp_path):
    path = tmp_path / "memory.db"
    store = SqliteStore(str(path), embedder=FakeEmbedder())
    fill(store)
    store.upsert_entity(Entity("e9", "Quillon", ["Zanzibar cousin"]))
    store.update_part(replace(store.get_part("a#0"), text="[removed]", data={}))
    store.add_claim(claim("c1", "[removed]"))  # replaced by add, same id
    store.upsert_entity(Entity("e9", "someone"))
    data = path.read_bytes().lower()
    assert b"zanzibar" not in data and b"quillon" not in data
    assert store.scan_text(["zanzibar", "quillon"]) == []
    store.close()


def test_quarantined_claims_leave_search(store):
    fill(store)
    store.update_claim(replace(store.get_claim("c1"), status="quarantined"))
    assert "c1" not in {h.id for h in store.search("Zanzibar", kinds=("claim",))}


def test_many_threads(store):
    errors = []

    def work(worker):
        try:
            for i in range(25):
                pid = f"w{worker}-{i}#0"
                store.add_part(part(pid, f"worker {worker} wrote item {i}"))
                store.search("worker item", k=5)
                store.scan_text(["nothing here"])
                if i % 5 == 0:
                    store.delete_parts([pid])
        except Exception as exc:  # reported by the assert below
            errors.append(exc)

    threads = [threading.Thread(target=work, args=(n,)) for n in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    assert len(store.parts()) == 6 * 20
