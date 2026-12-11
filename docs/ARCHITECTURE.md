# Architecture

## Goals, in priority order
1. **Correct and private**: nothing leaves the machine; deleting means deleted.
2. **Boring to operate**: one file, no server, backups with `cp`.
3. **Good recall for personal data**: personal queries mix facts ("2016", "Léo", "bills") and meaning ("the beach holiday"). Both are first-class.
4. **Small**: readable in an afternoon.

## Storage (SQLite)

| Table | Role |
|---|---|
| `records` | One row per memory. `meta` is free JSON for the application. |
| `record_tags`, `record_people` | Normalised labels (lower-case, no accents) for indexed filtering. |
| `records_fts` | FTS5 index on title, content and labels, `unicode61 remove_diacritics 2`. |
| `vectors` | float32 blob per record, with the embedder name, so a model change is detected (`reindex()`). |
| `rm_meta` | Schema version. |

`PRAGMA secure_delete=ON` overwrites deleted content. WAL mode allows readers during writes.

## Search pipeline

```
filters ──► SQL WHERE (bound params) ──► candidate set
query ──► FTS5 MATCH (quoted prefix terms, OR) ── BM25 rank ──┐
query ──► embedder ──► cosine over candidate vectors ─ rank ──┼─► RRF (k=60) × importance boost ─► hits
empty query ──► candidates ordered by occurred_at DESC ────────┘
```

- Keyword weights: title ×3, labels ×2, content ×1.
- Light stemming (`photos` → `photo*`) and a small FR/EN/DE stop-word list.
- RRF is used instead of mixing raw scores because BM25 and cosine are not on comparable scales.
- Importance (from `reinforce`) multiplies the fused score by `1 + 0.05 × importance`, importance ∈ [-5, 5]: it re-orders close results, it never hides or promotes an irrelevant one.

## Vector index

All vectors of the active model are loaded into one normalised numpy matrix, cached until the next write. Filters are applied by selecting rows. This is linear in the number of memories and deliberately simple; a dedicated ANN index (e.g. `sqlite-vec`) can replace `_vector_rank` without changing the API if a user outgrows it.

## Failure modes

| Situation | Behaviour |
|---|---|
| Embedder unreachable on write | Memory saved without vector, warning logged, `stats()["pending_vectors"]` > 0. |
| Embedder unreachable on search | Keyword results only. |
| Embedding model changed | Old vectors ignored (different `model`), `reindex()` recomputes. |
| numpy missing | Pure-Python fallback, correct but slow. |
