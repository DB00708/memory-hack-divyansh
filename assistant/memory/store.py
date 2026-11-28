"""SQLite memory store.

The participant's end-to-end diagram: "SQLite: parts, claims, supports, copied_from, FTS, vectors,
tombstones". The store keeps what it is told to keep. What to remember, update or forget is decided
by other modules.

Deleting leaves no readable text behind:
  - PRAGMA secure_delete overwrites freed bytes with zeros;
  - the FTS5 index is rebuilt, because a plain FTS5 delete keeps old words in older index segments;
  - VACUUM rewrites the database, so no stale copy stays inside a page or a free page;
  - the journal mode is DELETE (no write-ahead log that keeps old pages).
"""
from __future__ import annotations

import json
import logging
import sqlite3
import threading
import unicodedata
from dataclasses import asdict, fields
from typing import Any, Iterable, Sequence

from assistant.contracts import Claim, Entity, Part, SearchHit, Support, Tombstone

from . import search as hybrid

log = logging.getLogger(__name__)

_PART_COLUMNS = tuple(f.name for f in fields(Part))
_CLAIM_COLUMNS = tuple(f.name for f in fields(Claim))
_SUPPORT_COLUMNS = tuple(f.name for f in fields(Support))
# Columns that can hold words from a message. Changing one means the old words must be scrubbed.
_PART_TEXT = ("text", "said_by", "data", "relevance", "op")
_CLAIM_TEXT = ("subject_id", "predicate", "qualifier", "value", "span", "reason", "family", "text")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS parts (
    id TEXT PRIMARY KEY, message_id TEXT NOT NULL, ts TEXT NOT NULL, said_by TEXT NOT NULL,
    mode TEXT NOT NULL, text TEXT NOT NULL, channel TEXT NOT NULL, source TEXT NOT NULL,
    op TEXT NOT NULL, data TEXT NOT NULL, relevance TEXT NOT NULL, pending INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS parts_message ON parts(message_id);
CREATE TABLE IF NOT EXISTS claims (
    id TEXT PRIMARY KEY, subject_id TEXT NOT NULL, predicate TEXT NOT NULL,
    qualifier TEXT NOT NULL, value TEXT NOT NULL, span TEXT NOT NULL, origin TEXT NOT NULL,
    status TEXT NOT NULL, valid_from TEXT NOT NULL, valid_to TEXT, observed_at TEXT NOT NULL,
    reason TEXT NOT NULL, one_day INTEGER NOT NULL, family TEXT NOT NULL, text TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS claims_slot ON claims(subject_id, predicate, qualifier);
CREATE INDEX IF NOT EXISTS claims_family ON claims(family);
CREATE TABLE IF NOT EXISTS supports (
    claim_id TEXT NOT NULL, part_id TEXT NOT NULL, kind TEXT NOT NULL, copied_from TEXT,
    PRIMARY KEY (claim_id, part_id));
CREATE INDEX IF NOT EXISTS supports_part ON supports(part_id);
CREATE INDEX IF NOT EXISTS supports_copy ON supports(copied_from);
CREATE TABLE IF NOT EXISTS entities (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, aliases TEXT NOT NULL, resolved INTEGER NOT NULL);
CREATE VIRTUAL TABLE IF NOT EXISTS search_fts USING fts5(
    kind UNINDEXED, ref_id UNINDEXED, body, tokenize = 'porter unicode61 remove_diacritics 2');
CREATE TABLE IF NOT EXISTS vectors (
    kind TEXT NOT NULL, ref_id TEXT NOT NULL, vec BLOB NOT NULL, PRIMARY KEY (kind, ref_id));
CREATE TABLE IF NOT EXISTS tombstones (id TEXT PRIMARY KEY, ts TEXT NOT NULL, body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS actions (seq INTEGER PRIMARY KEY AUTOINCREMENT, record TEXT NOT NULL);
"""
_TABLES = ("parts", "claims", "supports", "entities", "search_fts", "vectors", "tombstones",
           "actions")

_DEFAULT_EMBEDDER: Any = object()


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _normal(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _strings(value: Any) -> Iterable[str]:
    """Every readable string inside a decoded JSON value, keys included."""
    if isinstance(value, dict):
        for key, item in value.items():
            yield str(key)
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)
    elif value is not None:
        yield str(value)


def _claim_body(claim: Claim) -> str:
    # model proposal, not approved: which claim fields are searchable
    pieces = [claim.text, claim.span, claim.value, claim.predicate.replace("_", " "),
              claim.qualifier.replace("_", " ")]
    return "\n".join(dict.fromkeys(p for p in pieces if p))


def _claim_meaning(claim: Claim) -> str:
    return claim.text or claim.span or _claim_body(claim)


class SqliteStore:
    """Implements contracts.Store. One connection guarded by one lock."""

    def __init__(self, path: str = ":memory:", embedder: Any = _DEFAULT_EMBEDDER):
        """`embedder`: any search.Embedder, or None for keyword search only. By default the
        bge-small model that build.sh saved is loaded, with keyword search as the fallback."""
        self._embedder = hybrid.load_embedder() if embedder is _DEFAULT_EMBEDDER else embedder
        self._lock = threading.RLock()
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        for pragma in ("secure_delete = ON", "journal_mode = DELETE", "temp_store = MEMORY"):
            self._db.execute(f"PRAGMA {pragma}").fetchall()
        self._db.executescript(_SCHEMA)

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # ---------------------------------------------------------------- internals ----
    def _tx(self):
        return _Transaction(self._db, self._lock)

    def _rows(self, sql: str, args: Sequence[Any] = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._db.execute(sql, tuple(args)).fetchall()

    def _scrub(self) -> None:
        """Call after text was removed or replaced, outside any transaction."""
        with self._lock:
            self._db.execute("INSERT INTO search_fts(search_fts) VALUES ('rebuild')")
            self._db.execute("VACUUM")

    def _vector(self, text: str) -> bytes | None:
        if self._embedder is None or not text.strip():
            return None
        try:
            return hybrid.to_blob(self._embedder.embed([text])[0])
        except Exception as exc:  # the row stays findable by keyword
            log.warning("embedding failed (%s): this row is keyword only", type(exc).__name__)
            return None

    def _unindex(self, kind: str, ref_id: str) -> None:
        self._db.execute("DELETE FROM search_fts WHERE kind = ? AND ref_id = ?", (kind, ref_id))
        self._db.execute("DELETE FROM vectors WHERE kind = ? AND ref_id = ?", (kind, ref_id))

    def _index(self, kind: str, ref_id: str, body: str, vector: bytes | None) -> None:
        self._unindex(kind, ref_id)
        if body.strip():
            self._db.execute("INSERT INTO search_fts(kind, ref_id, body) VALUES (?, ?, ?)",
                             (kind, ref_id, body))
        if vector is not None:
            self._db.execute("INSERT INTO vectors(kind, ref_id, vec) VALUES (?, ?, ?)",
                             (kind, ref_id, vector))

    def _insert(self, table: str, columns: Sequence[str], values: dict[str, Any]) -> None:
        marks = ", ".join("?" for _ in columns)
        self._db.execute(f"INSERT OR REPLACE INTO {table} ({', '.join(columns)}) VALUES ({marks})",
                         [values[c] for c in columns])

    def _update(self, table: str, columns: Sequence[str], values: dict[str, Any]) -> None:
        names = [c for c in columns if c != "id"]
        self._db.execute(f"UPDATE {table} SET {', '.join(f'{c} = ?' for c in names)} WHERE id = ?",
                         [values[c] for c in names] + [values["id"]])

    def _write_record(self, table: str, columns: Sequence[str], text_columns: Sequence[str],
                      values: dict[str, Any], body: str, meaning: str, *, must_exist: bool) -> None:
        """Insert or update one part or claim, with its keyword and vector rows."""
        kind = table[:-1]
        select = f"SELECT * FROM {table} WHERE id = ?"
        before = self._rows(select, (values["id"],))
        # Embed outside the lock when the text is new, so that readers do not wait for the model.
        unchanged = bool(before) and all(before[0][c] == values[c] for c in text_columns)
        vector = None if unchanged else self._vector(meaning)
        with self._tx():
            old = self._db.execute(select, (values["id"],)).fetchone()
            if old is None and must_exist:
                # Never let an update bring a deleted row back.
                raise KeyError(f"no {kind} with id {values['id']}")
            changed = old is None or any(old[c] != values[c] for c in text_columns)
            if old is None:
                self._insert(table, columns, values)
            else:
                self._update(table, columns, values)
            if changed:
                if vector is None and unchanged:  # the row moved under us
                    vector = self._vector(meaning)
                self._index(kind, values["id"], body, vector)
        if old is not None and any(old[c] and old[c] != values[c] for c in text_columns):
            self._scrub()

    def reset(self) -> None:
        with self._lock:
            with self._tx():
                for table in _TABLES:
                    self._db.execute(f"DELETE FROM {table}")
                self._db.execute("DELETE FROM sqlite_sequence")
            self._scrub()

    # ---------------------------------------------------------------- parts ----
    def _write_part(self, part: Part, *, must_exist: bool) -> None:
        values = asdict(part)
        values["data"] = _dumps(part.data)
        values["pending"] = int(part.pending)
        self._write_record("parts", _PART_COLUMNS, _PART_TEXT, values, part.text, part.text,
                           must_exist=must_exist)

    def add_part(self, part: Part) -> None:
        self._write_part(part, must_exist=False)

    def update_part(self, part: Part) -> None:
        self._write_part(part, must_exist=True)

    @staticmethod
    def _part(row: sqlite3.Row) -> Part:
        values = dict(row)
        values["data"] = json.loads(values["data"])
        values["pending"] = bool(values["pending"])
        return Part(**values)

    def get_part(self, part_id: str) -> Part | None:
        rows = self._rows("SELECT * FROM parts WHERE id = ?", (part_id,))
        return self._part(rows[0]) if rows else None

    def parts(self, *, message_id: str | None = None, pending: bool | None = None) -> list[Part]:
        where, args = _where({"message_id": message_id,
                              "pending": None if pending is None else int(pending)})
        return [self._part(r) for r in self._rows(f"SELECT * FROM parts{where} ORDER BY rowid", args)]

    def delete_parts(self, part_ids: Iterable[str]) -> None:
        """Also removes the support links of these parts. Read the links first if you need them.
        Links that only name a deleted part in `copied_from` stay, so copies can still be found."""
        self._delete_records("parts", "part_id", part_ids)

    def _delete_records(self, table: str, support_column: str, ids: Iterable[str]) -> None:
        ids = list(ids)
        if not ids:
            return
        with self._tx():
            for item in ids:
                self._db.execute(f"DELETE FROM {table} WHERE id = ?", (item,))
                self._db.execute(f"DELETE FROM supports WHERE {support_column} = ?", (item,))
                self._unindex(table[:-1], item)
        self._scrub()

    # ---------------------------------------------------------------- claims ----
    def _write_claim(self, claim: Claim, *, must_exist: bool) -> None:
        values = asdict(claim)
        values["one_day"] = int(claim.one_day)
        self._write_record("claims", _CLAIM_COLUMNS, _CLAIM_TEXT, values, _claim_body(claim),
                           _claim_meaning(claim), must_exist=must_exist)

    def add_claim(self, claim: Claim) -> None:
        self._write_claim(claim, must_exist=False)

    def update_claim(self, claim: Claim) -> None:
        self._write_claim(claim, must_exist=True)

    @staticmethod
    def _claim(row: sqlite3.Row) -> Claim:
        values = dict(row)
        values["one_day"] = bool(values["one_day"])
        return Claim(**values)

    def get_claim(self, claim_id: str) -> Claim | None:
        rows = self._rows("SELECT * FROM claims WHERE id = ?", (claim_id,))
        return self._claim(rows[0]) if rows else None

    def claims(self, *, subject_id: str | None = None, predicate: str | None = None,
               qualifier: str | None = None, family: str | None = None,
               statuses: Sequence[str] | None = None) -> list[Claim]:
        where, args = _where({"subject_id": subject_id, "predicate": predicate,
                              "qualifier": qualifier, "family": family})
        if statuses is not None:
            if not statuses:
                return []
            where += (" AND " if where else " WHERE ") + \
                f"status IN ({', '.join('?' for _ in statuses)})"
            args += list(statuses)
        return [self._claim(r) for r in
                self._rows(f"SELECT * FROM claims{where} ORDER BY rowid", args)]

    def delete_claims(self, claim_ids: Iterable[str]) -> None:
        self._delete_records("claims", "claim_id", claim_ids)

    # ---------------------------------------------------------------- supports ----
    def add_support(self, support: Support) -> None:
        with self._tx():
            self._insert("supports", _SUPPORT_COLUMNS, asdict(support))

    def supports(self, *, claim_id: str | None = None, part_id: str | None = None,
                 copied_from: str | None = None) -> list[Support]:
        where, args = _where({"claim_id": claim_id, "part_id": part_id,
                              "copied_from": copied_from})
        return [Support(**dict(r)) for r in
                self._rows(f"SELECT * FROM supports{where} ORDER BY rowid", args)]

    def delete_supports(self, *, claim_id: str | None = None, part_id: str | None = None) -> None:
        """Deletes the links that match every given filter. With no filter it deletes nothing."""
        where, args = _where({"claim_id": claim_id, "part_id": part_id})
        if not where:
            return
        with self._tx():
            self._db.execute(f"DELETE FROM supports{where}", args)

    # ---------------------------------------------------------------- entities ----
    def upsert_entity(self, entity: Entity) -> None:
        aliases = _dumps(entity.aliases)
        with self._tx():
            old = self._db.execute("SELECT * FROM entities WHERE id = ?", (entity.id,)).fetchone()
            self._insert("entities", ("id", "name", "aliases", "resolved"),
                         {"id": entity.id, "name": entity.name, "aliases": aliases,
                          "resolved": int(entity.resolved)})
        if old is not None and (old["name"] != entity.name or old["aliases"] != aliases):
            self._scrub()

    def entities(self, name: str | None = None) -> list[Entity]:
        """With `name`: entities whose name or an alias equals it, ignoring case and spacing."""
        found = [Entity(r["id"], r["name"], json.loads(r["aliases"]), bool(r["resolved"]))
                 for r in self._rows("SELECT * FROM entities ORDER BY rowid")]
        if name is None:
            return found
        wanted = _normal(name)
        return [e for e in found if wanted in {_normal(n) for n in [e.name, *e.aliases]}]

    def delete_entities(self, entity_ids: Iterable[str]) -> None:
        # model proposal, not approved: not in contracts.Store; forget needs it to delete everywhere
        ids = list(entity_ids)
        if not ids:
            return
        with self._tx():
            for item in ids:
                self._db.execute("DELETE FROM entities WHERE id = ?", (item,))
        self._scrub()

    # ---------------------------------------------------------------- search ----
    def search(self, query: str, k: int = 20,
               kinds: Sequence[str] = ("claim", "part")) -> list[SearchHit]:
        """Keyword (FTS5) plus meaning (bge-small) search. Deleted rows never return.
        Quarantined claims never return (Forget diagram: "Quarantine: out of search")."""
        if k <= 0 or not query.strip():
            return []
        query_blob = None
        if self._embedder is not None:
            try:
                query_blob = hybrid.to_blob(self._embedder.embed_query(query))
            except Exception as exc:
                log.warning("query embedding failed (%s): keyword only", type(exc).__name__)
        selects = []
        if "claim" in kinds:
            selects.append("SELECT 'claim', id FROM claims WHERE status != 'quarantined'")
        if "part" in kinds:
            selects.append("SELECT 'part', id FROM parts")
        if not selects:
            return []
        depth = max(k * 3, hybrid.MIN_DEPTH)
        with self._lock:
            allowed = {(r[0], r[1]) for r in self._db.execute(" UNION ALL ".join(selects))}
            rankings = [hybrid.keyword_ranking(self._db, query, allowed, depth)]
            if query_blob is not None:
                rows = [(r[0], r[1], r[2]) for r in
                        self._db.execute("SELECT kind, ref_id, vec FROM vectors ORDER BY rowid")
                        if (r[0], r[1]) in allowed]
                rankings.append(hybrid.vector_ranking(rows, query_blob, depth))
        return [SearchHit(kind, ref_id, score) for kind, ref_id, score in hybrid.fuse(rankings, k)]

    # ---------------------------------------------------------------- tombstones, actions ----
    def add_tombstone(self, tombstone: Tombstone) -> None:
        with self._tx():
            self._insert("tombstones", ("id", "ts", "body"),
                         {"id": tombstone.id, "ts": tombstone.ts, "body": _dumps(asdict(tombstone))})

    def tombstones(self) -> list[Tombstone]:
        return [Tombstone(**json.loads(r["body"]))
                for r in self._rows("SELECT body FROM tombstones ORDER BY rowid")]

    def add_action(self, record: dict[str, Any]) -> None:
        with self._tx():
            self._db.execute("INSERT INTO actions(record) VALUES (?)", (_dumps(record),))

    def actions(self) -> list[dict[str, Any]]:
        return [json.loads(r["record"])
                for r in self._rows("SELECT record FROM actions ORDER BY seq")]

    def delete_actions(self, needles: Sequence[str]) -> int:
        # model proposal, not approved: not in contracts.Store; forget needs it to delete everywhere
        wanted = [n for n in (_normal(x) for x in needles) if n]
        doomed = [r["seq"] for r in self._rows("SELECT seq, record FROM actions")
                  if _contains(_strings(json.loads(r["record"])), wanted)]
        if doomed:
            with self._tx():
                for seq in doomed:
                    self._db.execute("DELETE FROM actions WHERE seq = ?", (seq,))
            self._scrub()
        return len(doomed)

    # ---------------------------------------------------------------- leak scan ----
    def scan_text(self, needles: Sequence[str]) -> list[tuple[str, str]]:
        """Leak scan: (table, row id) for every stored text, search entry or action that contains a
        needle. Ignores case and spacing. Vectors hold no text; deletes remove them with the row."""
        wanted = [n for n in (_normal(x) for x in needles) if n]
        if not wanted:
            return []
        sources = (
            # table, query, row id, JSON columns
            ("parts", "SELECT * FROM parts", ("id",), ("data",)),
            ("claims", "SELECT * FROM claims", ("id",), ()),
            ("supports", "SELECT * FROM supports", ("claim_id", "part_id"), ()),
            ("entities", "SELECT * FROM entities", ("id",), ("aliases",)),
            ("search_fts", "SELECT kind, ref_id, body FROM search_fts", ("kind", "ref_id"), ()),
            ("vectors", "SELECT kind, ref_id FROM vectors", ("kind", "ref_id"), ()),
            ("tombstones", "SELECT * FROM tombstones", ("id",), ("body",)),
            ("actions", "SELECT * FROM actions", ("seq",), ("record",)),
        )
        leaks: list[tuple[str, str]] = []
        with self._lock:
            for table, sql, id_columns, json_columns in sources:
                for row in self._db.execute(sql):
                    texts: list[str] = []
                    for column in row.keys():
                        value = row[column]
                        if column in json_columns:
                            texts.extend(_strings(json.loads(value)))
                        elif isinstance(value, str):
                            texts.append(value)
                    if _contains(texts, wanted):
                        leaks.append((table, ":".join(str(row[c]) for c in id_columns)))
        return leaks


def _contains(texts: Iterable[str], wanted: Sequence[str]) -> bool:
    return any(needle in text for text in map(_normal, texts) for needle in wanted)


def _where(filters: dict[str, Any]) -> tuple[str, list[Any]]:
    used = {k: v for k, v in filters.items() if v is not None}
    clause = " WHERE " + " AND ".join(f"{k} = ?" for k in used) if used else ""
    return clause, list(used.values())


class _Transaction:
    """The lock plus BEGIN/COMMIT, so a row and its search rows change together."""

    def __init__(self, db: sqlite3.Connection, lock: threading.RLock):
        self._db, self._lock = db, lock

    def __enter__(self) -> None:
        self._lock.acquire()
        try:
            self._db.execute("BEGIN IMMEDIATE")
        except BaseException:
            self._lock.release()
            raise

    def __exit__(self, kind, value, trace) -> None:
        try:
            self._db.execute("ROLLBACK" if kind else "COMMIT")
        finally:
            self._lock.release()
