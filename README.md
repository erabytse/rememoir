<div align="center">
  <img src="https://raw.githubusercontent.com/erabytse/rememoir/main/docs/rememoir.png" alt="Rememoir" width="180" />

# Rememoir

**Local-first memory for AI agents. One SQLite file. Nothing leaves your machine.**

[![Tests](https://github.com/erabytse/rememoir/actions/workflows/test.yml/badge.svg)](https://github.com/erabytse/rememoir/actions/workflows/test.yml)
![Python](https://img.shields.io/badge/python-3.10%E2%80%933.13-blue)
![Dependencies](https://img.shields.io/badge/core%20dependencies-0-brightgreen)
![License](https://img.shields.io/badge/license-MIT-lightgrey)
</div>

Rememoir gives a local assistant (Ollama, llama.cpp, LM Studio…) a memory it can **search by meaning, filter by facts, and truly forget**. It was built for [UBRAAHA](https://github.com/erabytse/ubraaha), a private family assistant, and is usable by any Python agent.

```python
from erabytse_rememoir import Memory, OllamaEmbedder

mem = Memory("family.db", embedder=OllamaEmbedder("bge-m3"))   # embedder is optional

mem.add("Beach day in Sardinia, the kids built a huge sandcastle",
        kind="photo", people=["Léo", "Sara"], tags=["holidays"],
        occurred_at="2016-07-14", meta={"path": "photos/2016/IMG_0042.jpg"})

hits = mem.search("sandcastle at the sea",            # meaning (vectors) + words (BM25)
                  kind="photo", people_any=["Leo"],   # facts (SQL filters, accent-insensitive)
                  since="2016", until="2016")
print(hits[0].record.meta["path"], hits[0].matched_by)   # photos/2016/IMG_0042.jpg ['keyword', 'vector']
```

## Why Rememoir

| Need | What Rememoir does |
|---|---|
| "Photos of the kids **from 2016**" | Structured filters (`people_any`, `since/until`, `kind`, `tags`) run in SQL *before* ranking. Vector stores alone are bad at this. |
| "That bill about **electricity**" | Hybrid search: SQLite FTS5 (BM25, accent-insensitive) fused with cosine similarity via Reciprocal Rank Fusion. |
| Works when the model server is down | Keyword search needs no embedder. If Ollama is unreachable, memories are still stored; `reindex()` fills the vectors later. |
| "Forget this" | `forget()` is a hard delete with SQLite `secure_delete`. `expires_at` + `prune()` for memories that should not last. |
| Learn from feedback | `reinforce(id, +1 / -1)` adjusts an importance score that nudges ranking. Simple, explainable. |
| Several people, one server | `namespace` per person or audience (`family`, `parents`, `alice`…), enforced with bound SQL parameters. |
| Own your data | One `.db` file you can copy, back up, open with any SQLite tool, export to JSONL. |

## Install

```bash
pip install erabytse-rememoir            # core: standard library only
pip install "erabytse-rememoir[fast]"    # + numpy: required in practice as soon as you use an embedder
pip install "erabytse-rememoir[st]"      # + in-process sentence-transformers (pulls PyTorch)
```

Semantic search through Ollama needs no extra package: `ollama pull bge-m3` (multilingual) once, then pass `OllamaEmbedder("bge-m3")`.

## API in one screen

```python
mem = Memory(path, embedder=None)

rid = mem.add(content, kind="note", namespace="default", title="", tags=[], people=[],
              source="user", occurred_at=None, expires_at=None, importance=0.0, meta={})
mem.add_many([{...}, {...}])                  # one transaction, batched embeddings
mem.update(rid, content=..., tags=..., meta={...})   # meta is merged
mem.get(rid) / mem.get_many([ids])

mem.search(query="", limit=10, offset=0, min_similarity=None,
           namespace=None, namespaces=None, kind=None, kinds=None,
           tags_all=None, tags_any=None, people_all=None, people_any=None,
           since=None, until=None, source=None)     # -> [Hit(record, score, matched_by)]
mem.count(**filters) / mem.facets(**filters)        # counts by year, kind, tag, person

mem.reinforce(rid, delta)                    # feedback, importance clamped to [-5, 5]
mem.forget(rid) / mem.forget_where(**filters) / mem.prune()
mem.reindex(force=False)                     # after changing embedding model
mem.export_jsonl(path) / mem.import_jsonl(path) / mem.stats()
```

Dates accept `"2016"`, `"2016-07"`, `"2016-07-14"`, full ISO 8601, `date` or `datetime`. `until="2016"` means *through 31 Dec 2016*.

With a query, results are ranked by relevance. With an empty query, `search()` lists the filtered memories, newest first (a gallery, a list of bills…).

## Command line

```bash
rememoir --db family.db add "Facture EDF janvier 145 EUR" --kind invoice --tag edf --date 2024-01-15
rememoir --db family.db search "électricité" --kind invoice
rememoir --db family.db --ollama-model bge-m3 reindex
rememoir --db family.db stats
```

## Honest limits

- **Scale**: vectors are scanned brute-force. Without numpy this is only usable up to a few thousand memories. Measured on a 2-core cloud VM with numpy: 20,000 memories × 1024 dimensions → ~75 ms per hybrid search, plus the time your embedder takes for the query. Scanning is linear: expect roughly 0.4 s and 400 MB of RAM at 100k memories of 1024 dimensions. Beyond that, use a dedicated vector index.
- **Encryption at rest is not built in.** Use full-disk encryption (LUKS, BitLocker, FileVault) on the machine holding the `.db` file.
- **Not a multi-tenant security boundary.** Namespaces isolate queries correctly, but anyone with access to the file can read it.
- **Vector search always has a nearest neighbour.** Pass `min_similarity` (model-dependent, e.g. `0.45` for `bge-m3`) when irrelevant results matter.
- **Concurrency**: one process, many threads (SQLite WAL + a lock). Not designed for many writer processes.
- Pre-1.0: the API may still change. Breaking changes are listed in the [changelog](https://github.com/erabytse/rememoir/blob/main/CHANGELOG.md).

## Upgrading from 0.1.x

0.1.x used LanceDB + sentence-transformers. `RememoirDB(user_id=...)` still works (deprecated, maps `user_id` to a namespace) but the old LanceDB data is not migrated automatically. See [docs/MIGRATION.md](https://github.com/erabytse/rememoir/blob/main/docs/MIGRATION.md).

## Development

```bash
pip install -e ".[dev]"
pytest            # no network, no model download: tests use a deterministic HashEmbedder
ruff check .
```

Architecture notes: [docs/ARCHITECTURE.md](https://github.com/erabytse/rememoir/blob/main/docs/ARCHITECTURE.md). Contributions: [CONTRIBUTING.md](https://github.com/erabytse/rememoir/blob/main/CONTRIBUTING.md).

## License

MIT © Erabytse
