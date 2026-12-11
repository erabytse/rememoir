# Changelog

All notable changes to this project are documented here.
Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Versioning: [SemVer](https://semver.org/) (pre-1.0: minor versions may break the API).

## [0.2.0] - 2026-12-11

Complete rewrite after an internal audit. **Breaking.**

### Changed
- Storage moved from LanceDB to a single SQLite file (WAL). Core has **zero dependencies**.
- Embeddings are now pluggable and optional: `OllamaEmbedder` (no extra package), `SentenceTransformerEmbedder` (extra `[st]`), `HashEmbedder` (tests only).
- Default multilingual models (`bge-m3` via Ollama, `paraphrase-multilingual-MiniLM-L12-v2` in-process). The former default `all-MiniLM-L6-v2` was English-only.
- Development status set to Alpha (was Beta).

### Added
- `Memory` class: `add`, `add_many`, `update`, `get`, `get_many`, `search`, `count`, `facets`, `reinforce`, `forget`, `forget_where`, `prune`, `reindex`, `export_jsonl`, `import_jsonl`, `stats`.
- Hybrid search: FTS5/BM25 (accent-insensitive) + cosine similarity, fused with Reciprocal Rank Fusion.
- Structured filters: namespace(s), kind(s), tags (all/any), people (all/any), date range, source.
- Expiry (`expires_at`, `prune()`), hard deletion with SQLite `secure_delete`.
- Resilience: memories are stored even when the embedder is down; `reindex()` completes them later.
- `rememoir` command line tool.
- Test-suite without network access; CI on Python 3.10–3.13 with lint.

### Fixed
- **Security**: `user_id` was interpolated into a filter string (`f"user_id = '{...}'"`), allowing a crafted id to read other users' memories. All filters now use bound parameters.
- `__version__` reported 0.1.0 while the package was 0.1.3.
- Tag/type filters were applied after the vector limit, so searches could return fewer results than available.
- The embedding model was reloaded for every `RememoirDB` instance.

### Removed
- Unimplemented claims from the README ("feedback-aware learning", "forgets noise", "zero external dependencies" in 0.1.x).
- Stray files committed by mistake (`77.0`: pip output containing a local Windows path, `test.py`).

### Examples
- `examples/integrate_with_uassistant.py` replaced by `examples/quickstart.py` (no model needed) and `examples/ollama_agent.py`.

### Deprecated
- `RememoirDB(user_id, db_path)`: kept as a thin wrapper over `Memory`. Will be removed in 0.4.

## [0.1.3] - 2026-02-20
- README fixes, CONTRIBUTING.md, basic tests and CI.

## [0.1.2] - 2026-01-22
- Initial PyPI release: `RememoirDB.add()`, `.search()` on LanceDB.
