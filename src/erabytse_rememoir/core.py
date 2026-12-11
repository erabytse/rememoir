"""Rememoir core: a local memory store for AI agents, in one SQLite file.

Design choices (see docs/ARCHITECTURE.md):
- SQLite is the single source of truth: one file, ACID, trivial backup.
- Keyword recall: SQLite FTS5 (BM25, accent-insensitive). Always available.
- Semantic recall: optional embedder; vectors stored as float32 blobs and
  scanned brute-force (fine up to ~100k memories on a home server).
- Structured filters (namespace, kind, tags, people, dates) are plain SQL with
  bound parameters, applied *before* ranking.
- Results from both retrievers are fused with Reciprocal Rank Fusion.
"""

from __future__ import annotations

import json
import logging
import math
import os
import sqlite3
import threading
import uuid
from array import array
from collections.abc import Iterable, Iterator, Sequence
from typing import Any

from typing_extensions import Self

from ._util import (
    DateLike,
    clean_labels,
    fts_query,
    norm_key,
    now_iso,
    period_end,
    period_start,
    to_iso,
)
from .embedders import Embedder, EmbedderError
from .models import Hit, Record

try:  # numpy is optional: it only speeds up vector search.
    import numpy as _np
except ImportError:  # pragma: no cover
    _np = None

log = logging.getLogger("rememoir")

SCHEMA_VERSION = 2
RRF_K = 60

_SCHEMA = """
CREATE TABLE IF NOT EXISTS rm_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS records (
    id          TEXT PRIMARY KEY,
    namespace   TEXT NOT NULL,
    kind        TEXT NOT NULL,
    title       TEXT NOT NULL DEFAULT '',
    content     TEXT NOT NULL,
    tags_json   TEXT NOT NULL DEFAULT '[]',
    people_json TEXT NOT NULL DEFAULT '[]',
    source      TEXT NOT NULL DEFAULT 'user',
    occurred_at TEXT,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    expires_at  TEXT,
    importance  REAL NOT NULL DEFAULT 0,
    meta        TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS ix_records_ns_kind_date ON records(namespace, kind, occurred_at);
CREATE INDEX IF NOT EXISTS ix_records_expires ON records(expires_at) WHERE expires_at IS NOT NULL;
CREATE TABLE IF NOT EXISTS record_tags (
    record_id TEXT NOT NULL REFERENCES records(id) ON DELETE CASCADE,
    tag       TEXT NOT NULL,
    PRIMARY KEY (record_id, tag)
);
CREATE INDEX IF NOT EXISTS ix_tags_tag ON record_tags(tag);
CREATE TABLE IF NOT EXISTS record_people (
    record_id TEXT NOT NULL REFERENCES records(id) ON DELETE CASCADE,
    person    TEXT NOT NULL,
    PRIMARY KEY (record_id, person)
);
CREATE INDEX IF NOT EXISTS ix_people_person ON record_people(person);
CREATE VIRTUAL TABLE IF NOT EXISTS records_fts USING fts5(
    id UNINDEXED, title, content, labels,
    tokenize = 'unicode61 remove_diacritics 2'
);
CREATE TABLE IF NOT EXISTS vectors (
    record_id TEXT PRIMARY KEY REFERENCES records(id) ON DELETE CASCADE,
    model     TEXT NOT NULL,
    dim       INTEGER NOT NULL,
    vec       BLOB NOT NULL
);
"""

_COLUMNS = (
    "id, namespace, kind, title, content, tags_json, people_json, source, "
    "occurred_at, created_at, updated_at, expires_at, importance, meta"
)


def _pack(vec: Sequence[float]) -> bytes:
    return array("f", vec).tobytes()


def _unpack(blob: bytes) -> list[float]:
    a = array("f")
    a.frombytes(blob)
    return a.tolist()


class Memory:
    """A local, inspectable memory store.

    >>> mem = Memory("family.db")                      # keyword-only, zero dependency
    >>> mem = Memory("family.db", embedder=OllamaEmbedder("bge-m3"))  # + semantic recall
    """

    def __init__(self, path: str = "rememoir.db", embedder: Embedder | None = None) -> None:
        if path != ":memory:":
            parent = os.path.dirname(os.path.abspath(path))
            os.makedirs(parent, exist_ok=True)
        self.path = path
        self.embedder = embedder
        if embedder is not None and _np is None:
            log.warning("numpy is not installed: vector search will be slow. pip install erabytse-rememoir[fast]")
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.execute("PRAGMA secure_delete = ON")  # forget() really overwrites data
        if path != ":memory:":
            self._conn.execute("PRAGMA journal_mode = WAL")
        self._conn.executescript(_SCHEMA)
        self._set_meta("schema_version", str(SCHEMA_VERSION))
        self._generation = 0
        self._vcache: tuple[int, str, list[str], Any] | None = None

    # ------------------------------------------------------------------ plumbing
    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _set_meta(self, key: str, value: str) -> None:
        self._conn.execute(
            "INSERT INTO rm_meta(key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )

    def _tx(self) -> _Tx:
        return _Tx(self)

    @staticmethod
    def _row_to_record(row: sqlite3.Row) -> Record:
        return Record(
            id=row["id"],
            namespace=row["namespace"],
            kind=row["kind"],
            title=row["title"],
            content=row["content"],
            tags=json.loads(row["tags_json"]),
            people=json.loads(row["people_json"]),
            source=row["source"],
            occurred_at=row["occurred_at"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            expires_at=row["expires_at"],
            importance=row["importance"],
            meta=json.loads(row["meta"]),
        )

    @staticmethod
    def _embed_text(title: str, content: str) -> str:
        return f"{title}\n{content}".strip()

    def _write_indexes(self, rec_id: str, title: str, content: str, tags: list[str], people: list[str]) -> None:
        c = self._conn
        c.execute("DELETE FROM record_tags WHERE record_id = ?", (rec_id,))
        c.execute("DELETE FROM record_people WHERE record_id = ?", (rec_id,))
        c.executemany(
            "INSERT OR IGNORE INTO record_tags(record_id, tag) VALUES (?, ?)",
            [(rec_id, norm_key(t)) for t in tags],
        )
        c.executemany(
            "INSERT OR IGNORE INTO record_people(record_id, person) VALUES (?, ?)",
            [(rec_id, norm_key(p)) for p in people],
        )
        c.execute("DELETE FROM records_fts WHERE id = ?", (rec_id,))
        c.execute(
            "INSERT INTO records_fts(id, title, content, labels) VALUES (?, ?, ?, ?)",
            (rec_id, title, content, " ".join(tags + people)),
        )

    def _store_vectors(self, items: list[tuple[str, str]]) -> int:
        """items: (record_id, text). Never raises: a memory is kept even if embedding fails."""
        if not self.embedder or not items:
            return 0
        try:
            vectors = self.embedder.embed([t for _, t in items])
        except EmbedderError as exc:
            log.warning("Embedding skipped (%s). Run reindex() later.", exc)
            return 0
        self._conn.executemany(
            "INSERT INTO vectors(record_id, model, dim, vec) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(record_id) DO UPDATE SET model=excluded.model, dim=excluded.dim, vec=excluded.vec",
            [(rid, self.embedder.name, len(v), _pack(v)) for (rid, _), v in zip(items, vectors, strict=True)],
        )
        return len(vectors)

    # ------------------------------------------------------------------ write API
    def add(
        self,
        content: str,
        *,
        kind: str = "note",
        namespace: str = "default",
        title: str = "",
        tags: Iterable[str] | None = None,
        people: Iterable[str] | None = None,
        source: str = "user",
        occurred_at: DateLike = None,
        expires_at: DateLike = None,
        importance: float = 0.0,
        meta: dict[str, Any] | None = None,
        id: str | None = None,
    ) -> str:
        """Store one memory and return its id."""
        return self.add_many(
            [
                {
                    "content": content, "kind": kind, "namespace": namespace, "title": title, "tags": tags,
                    "people": people, "source": source, "occurred_at": occurred_at, "expires_at": expires_at,
                    "importance": importance, "meta": meta, "id": id,
                }
            ]
        )[0]

    def add_many(self, items: Iterable[dict[str, Any]]) -> list[str]:
        """Bulk insert (one transaction, batched embeddings). Each item takes add()'s arguments."""
        ids: list[str] = []
        to_embed: list[tuple[str, str]] = []
        with self._lock, self._tx():
            for it in items:
                content = str(it.get("content") or "").strip()
                if not content:
                    raise ValueError("content must not be empty")
                rec_id = it.get("id") or uuid.uuid4().hex
                title = str(it.get("title") or "")
                tags = clean_labels(it.get("tags"))
                people = clean_labels(it.get("people"))
                ts = now_iso()
                self._conn.execute(
                    f"INSERT INTO records({_COLUMNS}) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        rec_id, it.get("namespace") or "default", it.get("kind") or "note", title, content,
                        json.dumps(tags, ensure_ascii=False), json.dumps(people, ensure_ascii=False),
                        it.get("source") or "user", to_iso(it.get("occurred_at")), ts, ts,
                        to_iso(it.get("expires_at")), float(it.get("importance") or 0.0),
                        json.dumps(it.get("meta") or {}, ensure_ascii=False),
                    ),
                )
                self._write_indexes(rec_id, title, content, tags, people)
                ids.append(rec_id)
                to_embed.append((rec_id, self._embed_text(title, content)))
            self._store_vectors(to_embed)
        return ids

    def update(self, rec_id: str, **fields: Any) -> Record:
        """Change any of: content, title, kind, namespace, tags, people, source,
        occurred_at, expires_at, importance, meta (meta is merged, not replaced)."""
        allowed = {"content", "title", "kind", "namespace", "tags", "people", "source",
                   "occurred_at", "expires_at", "importance", "meta"}
        unknown = set(fields) - allowed
        if unknown:
            raise TypeError(f"Unknown field(s): {sorted(unknown)}")
        with self._lock, self._tx():
            rec = self.get(rec_id)
            if rec is None:
                raise KeyError(rec_id)
            if "content" in fields:
                rec.content = str(fields["content"]).strip()
                if not rec.content:
                    raise ValueError("content must not be empty")
            for key in ("title", "kind", "namespace", "source"):
                if key in fields:
                    setattr(rec, key, str(fields[key]))
            if "tags" in fields:
                rec.tags = clean_labels(fields["tags"])
            if "people" in fields:
                rec.people = clean_labels(fields["people"])
            if "occurred_at" in fields:
                rec.occurred_at = to_iso(fields["occurred_at"])
            if "expires_at" in fields:
                rec.expires_at = to_iso(fields["expires_at"])
            if "importance" in fields:
                rec.importance = float(fields["importance"])
            if "meta" in fields:
                rec.meta.update(fields["meta"] or {})
            rec.updated_at = now_iso()
            self._conn.execute(
                "UPDATE records SET namespace=?, kind=?, title=?, content=?, tags_json=?, people_json=?, "
                "source=?, occurred_at=?, updated_at=?, expires_at=?, importance=?, meta=? WHERE id=?",
                (
                    rec.namespace, rec.kind, rec.title, rec.content,
                    json.dumps(rec.tags, ensure_ascii=False), json.dumps(rec.people, ensure_ascii=False),
                    rec.source, rec.occurred_at, rec.updated_at, rec.expires_at, rec.importance,
                    json.dumps(rec.meta, ensure_ascii=False), rec.id,
                ),
            )
            self._write_indexes(rec.id, rec.title, rec.content, rec.tags, rec.people)
            if {"content", "title"} & set(fields):
                self._conn.execute("DELETE FROM vectors WHERE record_id = ?", (rec.id,))
                self._store_vectors([(rec.id, self._embed_text(rec.title, rec.content))])
        return rec

    def reinforce(self, rec_id: str, delta: float = 1.0) -> float:
        """Feedback signal: +1 'this was useful', -1 'this was wrong/irrelevant'.
        Importance is clamped to [-5, 5] and nudges ranking (never filters)."""
        with self._lock, self._tx():
            n = self._conn.execute(
                "UPDATE records SET importance = MAX(-5, MIN(5, importance + ?)), updated_at = ? WHERE id = ?",
                (float(delta), now_iso(), rec_id),
            ).rowcount
            if n == 0:
                raise KeyError(rec_id)
            return self._conn.execute("SELECT importance FROM records WHERE id = ?", (rec_id,)).fetchone()[0]

    def forget(self, rec_id: str) -> bool:
        """Hard delete (with SQLite secure_delete): the memory is gone, not flagged."""
        with self._lock, self._tx():
            self._conn.execute("DELETE FROM records_fts WHERE id = ?", (rec_id,))
            n = self._conn.execute("DELETE FROM records WHERE id = ?", (rec_id,)).rowcount
        return n > 0

    def forget_where(self, **filters: Any) -> int:
        """Delete every memory matching the same filters as search(). Requires at least one filter."""
        if not any(v not in (None, [], ()) for v in filters.values()):
            raise ValueError("forget_where() needs at least one filter (refusing to wipe everything)")
        where, params = self._where(**filters, include_expired=True)
        with self._lock, self._tx():
            ids = [r[0] for r in self._conn.execute(f"SELECT r.id FROM records r WHERE {where}", params)]
            for rid in ids:
                self._conn.execute("DELETE FROM records_fts WHERE id = ?", (rid,))
                self._conn.execute("DELETE FROM records WHERE id = ?", (rid,))
        return len(ids)

    def prune(self, now: DateLike = None) -> int:
        """Delete memories whose expires_at is in the past. Call it daily."""
        cutoff = to_iso(now) or now_iso()
        with self._lock, self._tx():
            ids = [r[0] for r in self._conn.execute(
                "SELECT id FROM records WHERE expires_at IS NOT NULL AND expires_at <= ?", (cutoff,))]
            for rid in ids:
                self._conn.execute("DELETE FROM records_fts WHERE id = ?", (rid,))
                self._conn.execute("DELETE FROM records WHERE id = ?", (rid,))
        return len(ids)

    def reindex(self, force: bool = False, batch: int = 64) -> int:
        """(Re)compute vectors: missing ones, ones from another model, or all if force=True."""
        if not self.embedder:
            raise EmbedderError("No embedder configured")
        name = self.embedder.name
        with self._lock:
            if force:
                rows = self._conn.execute("SELECT id, title, content FROM records").fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT r.id, r.title, r.content FROM records r LEFT JOIN vectors v ON v.record_id = r.id "
                    "WHERE v.record_id IS NULL OR v.model != ?", (name,)
                ).fetchall()
            done = 0
            for i in range(0, len(rows), batch):
                chunk = rows[i : i + batch]
                with self._tx():
                    done += self._store_vectors([(r[0], self._embed_text(r[1], r[2])) for r in chunk])
        return done

    # ------------------------------------------------------------------ read API
    def get(self, rec_id: str) -> Record | None:
        row = self._conn.execute(f"SELECT {_COLUMNS} FROM records WHERE id = ?", (rec_id,)).fetchone()
        return self._row_to_record(row) if row else None

    def get_many(self, ids: Sequence[str]) -> list[Record]:
        if not ids:
            return []
        found: dict[str, Record] = {}
        for i in range(0, len(ids), 500):
            chunk = list(ids[i : i + 500])
            q = f"SELECT {_COLUMNS} FROM records WHERE id IN ({','.join('?' * len(chunk))})"
            for row in self._conn.execute(q, chunk):
                found[row["id"]] = self._row_to_record(row)
        return [found[i] for i in ids if i in found]

    def _where(
        self,
        namespace: str | None = None,
        namespaces: Sequence[str] | None = None,
        kind: str | None = None,
        kinds: Sequence[str] | None = None,
        tags_all: Sequence[str] | None = None,
        tags_any: Sequence[str] | None = None,
        people_all: Sequence[str] | None = None,
        people_any: Sequence[str] | None = None,
        since: DateLike = None,
        until: DateLike = None,
        source: str | None = None,
        include_expired: bool = False,
    ) -> tuple[str, list[Any]]:
        clauses, params = ["1=1"], []  # type: Tuple[List[str], List[Any]]
        ns = list(namespaces or []) + ([namespace] if namespace else [])
        if ns:
            clauses.append(f"r.namespace IN ({','.join('?' * len(ns))})")
            params += ns
        ks = list(kinds or []) + ([kind] if kind else [])
        if ks:
            clauses.append(f"r.kind IN ({','.join('?' * len(ks))})")
            params += ks
        for t in tags_all or []:
            clauses.append("EXISTS (SELECT 1 FROM record_tags t WHERE t.record_id = r.id AND t.tag = ?)")
            params.append(norm_key(t))
        if tags_any:
            clauses.append(
                f"EXISTS (SELECT 1 FROM record_tags t WHERE t.record_id = r.id AND t.tag IN ({','.join('?' * len(tags_any))}))"
            )
            params += [norm_key(t) for t in tags_any]
        for p in people_all or []:
            clauses.append("EXISTS (SELECT 1 FROM record_people p WHERE p.record_id = r.id AND p.person = ?)")
            params.append(norm_key(p))
        if people_any:
            clauses.append(
                f"EXISTS (SELECT 1 FROM record_people p WHERE p.record_id = r.id AND p.person IN ({','.join('?' * len(people_any))}))"
            )
            params += [norm_key(p) for p in people_any]
        if since:
            clauses.append("r.occurred_at >= ?")
            params.append(period_start(since))
        if until:
            clauses.append("r.occurred_at <= ?")
            params.append(period_end(until))
        if source:
            clauses.append("r.source = ?")
            params.append(source)
        if not include_expired:
            clauses.append("(r.expires_at IS NULL OR r.expires_at > ?)")
            params.append(now_iso())
        return " AND ".join(clauses), params

    def _vector_matrix(self, model: str) -> tuple[list[str], Any]:
        """Cache all vectors of one model; invalidated by any write."""
        if self._vcache and self._vcache[0] == self._generation and self._vcache[1] == model:
            return self._vcache[2], self._vcache[3]
        ids, vecs = [], []
        for rid, blob in self._conn.execute("SELECT record_id, vec FROM vectors WHERE model = ?", (model,)):
            ids.append(rid)
            vecs.append(blob)
        if _np is not None and vecs:
            mat = _np.frombuffer(b"".join(vecs), dtype=_np.float32).reshape(len(vecs), -1)
            norms = _np.linalg.norm(mat, axis=1, keepdims=True)
            mat = mat / _np.where(norms == 0, 1, norms)
        else:
            mat = [_unpack(b) for b in vecs]
            mat = [[x / (math.sqrt(sum(y * y for y in v)) or 1.0) for x in v] for v in mat]
        self._vcache = (self._generation, model, ids, mat)
        return ids, mat

    def search(
        self,
        query: str = "",
        *,
        limit: int = 10,
        offset: int = 0,
        min_similarity: float | None = None,
        **filters: Any,
    ) -> list[Hit]:
        """Hybrid search. Filters (namespace(s), kind(s), tags_all/any, people_all/any,
        since/until, source) restrict the candidates first; then keyword (FTS5/BM25)
        and vector (cosine) rankings are fused with RRF, nudged by importance.

        With an empty query, returns the filtered memories, most recent first.
        """
        where, params = self._where(**filters)
        query = (query or "").strip()
        pool = max((limit + offset) * 5, 50)
        with self._lock:
            ranks: dict[str, dict[str, int]] = {}
            match = fts_query(query) if query else None
            if match:
                rows = self._conn.execute(
                    f"SELECT r.id FROM records_fts f JOIN records r ON r.id = f.id "
                    f"WHERE records_fts MATCH ? AND {where} ORDER BY bm25(records_fts, 0, 3.0, 1.0, 2.0) LIMIT ?",
                    [match, *params, pool],
                ).fetchall()
                for i, row in enumerate(rows):
                    ranks.setdefault(row[0], {})["keyword"] = i
            if query and self.embedder:
                self._vector_rank(query, where, params, pool, min_similarity, ranks)
            if not query:
                rows = self._conn.execute(
                    f"SELECT r.id FROM records r WHERE {where} "
                    f"ORDER BY r.occurred_at IS NULL, r.occurred_at DESC, r.created_at DESC LIMIT ? OFFSET ?",
                    [*params, limit, offset],
                ).fetchall()
                recs = self.get_many([r[0] for r in rows])
                return [Hit(record=r, score=0.0, matched_by=["filter"]) for r in recs]
            if not ranks:
                return []
            records = {r.id: r for r in self.get_many(list(ranks))}
            hits = []
            for rid, by in ranks.items():
                if rid not in records:
                    continue
                rrf = sum(1.0 / (RRF_K + rank + 1) for rank in by.values())
                boost = 1.0 + 0.05 * max(-5.0, min(5.0, records[rid].importance))
                hits.append(Hit(record=records[rid], score=round(rrf * boost, 6), matched_by=sorted(by)))
            hits.sort(key=lambda h: h.score, reverse=True)
            return hits[offset : offset + limit]

    def _vector_rank(self, query, where, params, pool, min_similarity, ranks) -> None:
        try:
            qvec = self.embedder.embed([query])[0]
        except EmbedderError as exc:
            log.warning("Vector search skipped: %s", exc)
            return
        ids, mat = self._vector_matrix(self.embedder.name)
        if not ids:
            return
        allowed = {r[0] for r in self._conn.execute(f"SELECT r.id FROM records r WHERE {where}", params)}
        rows = [i for i, rid in enumerate(ids) if rid in allowed]
        if not rows:
            return
        if _np is not None:
            q = _np.asarray(qvec, dtype=_np.float32)
            q = q / (_np.linalg.norm(q) or 1.0)
            sims = mat[rows] @ q
            scored = sorted(zip(rows, sims.tolist(), strict=True), key=lambda x: x[1], reverse=True)
        else:
            qn = math.sqrt(sum(x * x for x in qvec)) or 1.0
            q = [x / qn for x in qvec]
            scored = sorted(((i, sum(a * b for a, b in zip(mat[i], q, strict=True))) for i in rows),
                            key=lambda x: x[1], reverse=True)
        for rank, (i, sim) in enumerate(scored[:pool]):
            if min_similarity is not None and sim < min_similarity:
                break
            ranks.setdefault(ids[i], {})["vector"] = rank

    def count(self, **filters: Any) -> int:
        where, params = self._where(**filters)
        return self._conn.execute(f"SELECT COUNT(*) FROM records r WHERE {where}", params).fetchone()[0]

    def facets(self, **filters: Any) -> dict[str, dict[str, int]]:
        """Counts by year, kind, tag and person for the filtered set (for UIs)."""
        where, params = self._where(**filters)
        out: dict[str, dict[str, int]] = {}
        q = {
            "years": f"SELECT substr(r.occurred_at,1,4) k, COUNT(*) FROM records r WHERE {where} AND r.occurred_at IS NOT NULL GROUP BY k ORDER BY k DESC",
            "kinds": f"SELECT r.kind k, COUNT(*) FROM records r WHERE {where} GROUP BY k ORDER BY 2 DESC",
            "tags": f"SELECT t.tag k, COUNT(*) FROM record_tags t JOIN records r ON r.id = t.record_id WHERE {where} GROUP BY k ORDER BY 2 DESC LIMIT 50",
            "people": f"SELECT p.person k, COUNT(*) FROM record_people p JOIN records r ON r.id = p.record_id WHERE {where} GROUP BY k ORDER BY 2 DESC LIMIT 50",
        }
        for name, sql in q.items():
            out[name] = {row[0]: row[1] for row in self._conn.execute(sql, params)}
        return out

    def iter_records(self, **filters: Any) -> Iterator[Record]:
        where, params = self._where(include_expired=True, **filters)
        for row in self._conn.execute(f"SELECT {_COLUMNS} FROM records r WHERE {where} ORDER BY created_at", params):
            yield self._row_to_record(row)

    # ------------------------------------------------------------------ portability
    def export_jsonl(self, path: str, **filters: Any) -> int:
        """Human-readable backup (no vectors: they are recomputed on import)."""
        n = 0
        with open(path, "w", encoding="utf-8") as fh:
            for rec in self.iter_records(**filters):
                fh.write(json.dumps(rec.to_dict(), ensure_ascii=False) + "\n")
                n += 1
        return n

    def import_jsonl(self, path: str, skip_existing: bool = True) -> int:
        items = []
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                if not line.strip():
                    continue
                d = json.loads(line)
                if skip_existing and d.get("id") and self.get(d["id"]):
                    continue
                d.pop("created_at", None)
                d.pop("updated_at", None)
                items.append(d)
        return len(self.add_many(items)) if items else 0

    def stats(self) -> dict[str, Any]:
        c = self._conn
        total = c.execute("SELECT COUNT(*) FROM records").fetchone()[0]
        model = self.embedder.name if self.embedder else None
        with_vec = c.execute("SELECT COUNT(*) FROM vectors WHERE model = ?", (model,)).fetchone()[0] if model else 0
        by_ns = {r[0]: r[1] for r in c.execute("SELECT namespace, COUNT(*) FROM records GROUP BY namespace")}
        size = os.path.getsize(self.path) if self.path != ":memory:" and os.path.exists(self.path) else 0
        return {
            "records": total,
            "by_namespace": by_ns,
            "embedder": model,
            "vectors": with_vec,
            "pending_vectors": (total - with_vec) if model else None,
            "db_bytes": size,
            "schema_version": SCHEMA_VERSION,
        }


class _Tx:
    """Re-entrant transaction helper (SAVEPOINTs) that also bumps the cache generation."""

    def __init__(self, mem: Memory) -> None:
        self.mem = mem
        self.name = f"sp_{uuid.uuid4().hex[:8]}"

    def __enter__(self) -> None:
        self.mem._conn.execute(f"SAVEPOINT {self.name}")

    def __exit__(self, exc_type, exc, tb) -> None:
        c = self.mem._conn
        if exc_type is None:
            c.execute(f"RELEASE {self.name}")
            self.mem._generation += 1
        else:
            c.execute(f"ROLLBACK TO {self.name}")
            c.execute(f"RELEASE {self.name}")
