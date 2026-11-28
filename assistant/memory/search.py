"""Hybrid search: FTS5 keyword plus bge-small meaning search.

The participant's recall diagram says "keyword + bge-small". How the two lists are combined is not
drawn:
    # model proposal, not approved: reciprocal rank fusion of the two ranked lists, no score threshold
"""
from __future__ import annotations

import logging
import os
import re
import sqlite3
import threading
from typing import Protocol, Sequence

log = logging.getLogger(__name__)

MODEL_NAME = "BAAI/bge-small-en-v1.5"
# build.sh saves the model here at Docker build time. Keep the two defaults equal.
DEFAULT_MODEL_DIR = "/opt/memento/models"
RRF_K = 60
MIN_DEPTH = 50

# Dropped from keyword queries so that "what is the ..." does not match every row.
_STOPWORDS = frozenset(
    "a about am an and any are as at be been but by can could did do does for from had has have he "
    "her him his how i if in is it its me my of on or our she should so that the their them then "
    "there they this to was we were what when where which who whom why will with would you your".split())


class Embedder(Protocol):
    def embed(self, texts: Sequence[str]) -> Sequence[Sequence[float]]: ...
    def embed_query(self, text: str) -> Sequence[float]: ...


def model_dir() -> str:
    return os.environ.get("MEMENTO_MODEL_DIR") or DEFAULT_MODEL_DIR


class FastEmbedder:
    """bge-small through fastembed, loaded from the local folder only. Never downloads."""

    def __init__(self, directory: str | None = None):
        from fastembed import TextEmbedding

        self._model = TextEmbedding(model_name=MODEL_NAME, cache_dir=directory or model_dir(),
                                    local_files_only=True)
        self._lock = threading.Lock()

    def embed(self, texts: Sequence[str]) -> list:
        with self._lock:
            return list(self._model.embed(list(texts)))

    def embed_query(self, text: str):
        with self._lock:
            return next(iter(self._model.query_embed(text)))


_cache: dict[str, Embedder | None] = {}
_cache_lock = threading.Lock()


def load_embedder(directory: str | None = None) -> Embedder | None:
    """One embedder per folder per process. None means keyword search only."""
    directory = directory or model_dir()
    with _cache_lock:
        if directory not in _cache:
            try:
                embedder = FastEmbedder(directory)
                embedder.embed_query("warm up")
                _cache[directory] = embedder
                log.info("meaning search ready: %s from %s", MODEL_NAME, directory)
            except Exception as exc:  # missing package, missing files or a broken model
                log.warning("embedding model %s did not load from %s (%s): search is KEYWORD ONLY",
                            MODEL_NAME, directory, type(exc).__name__)
                _cache[directory] = None
        return _cache[directory]


def to_blob(vector) -> bytes | None:
    """Unit-length float32 bytes, or None for an empty or zero vector."""
    import numpy as np

    array = np.asarray(vector, dtype=np.float32).ravel()
    norm = float(np.linalg.norm(array))
    if not array.size or not np.isfinite(norm) or norm == 0.0:
        return None
    return (array / norm).astype(np.float32).tobytes()


def fts_query(query: str) -> str:
    """Turn free text into a safe FTS5 expression: quoted words joined by OR."""
    words = list(dict.fromkeys(w.casefold() for w in re.findall(r"[^\W_]+", query)))
    kept = [w for w in words if w not in _STOPWORDS and len(w) > 1] or words
    return " OR ".join(f'"{w}"' for w in kept[:64])


def keyword_ranking(conn: sqlite3.Connection, query: str, allowed: set[tuple[str, str]],
                    limit: int) -> list[tuple[str, str]]:
    expression = fts_query(query)
    if not expression:
        return []
    rows = conn.execute(
        "SELECT kind, ref_id FROM search_fts WHERE search_fts MATCH ? "
        "ORDER BY bm25(search_fts), rowid", (expression,))
    ranked: list[tuple[str, str]] = []
    for kind, ref_id in rows:
        if (kind, ref_id) in allowed:
            ranked.append((kind, ref_id))
            if len(ranked) >= limit:
                break
    return ranked


def vector_ranking(rows: Sequence[tuple[str, str, bytes]], query_blob: bytes,
                   limit: int) -> list[tuple[str, str]]:
    """rows: (kind, ref_id, unit vector). Cosine similarity, best first."""
    import numpy as np

    rows = [r for r in rows if len(r[2]) == len(query_blob)]
    if not rows:
        return []
    matrix = np.frombuffer(b"".join(r[2] for r in rows), dtype=np.float32).reshape(len(rows), -1)
    scores = matrix @ np.frombuffer(query_blob, dtype=np.float32)
    order = np.argsort(-scores, kind="stable")[:limit]
    return [(rows[i][0], rows[i][1]) for i in order]


def fuse(rankings: Sequence[Sequence[tuple[str, str]]], k: int) -> list[tuple[str, str, float]]:
    """Reciprocal rank fusion."""
    scores: dict[tuple[str, str], float] = {}
    for ranking in rankings:
        for rank, key in enumerate(ranking, start=1):
            scores[key] = scores.get(key, 0.0) + 1.0 / (RRF_K + rank)
    best = sorted(scores.items(), key=lambda item: (-item[1], item[0]))[:k]
    return [(kind, ref_id, score) for (kind, ref_id), score in best]
