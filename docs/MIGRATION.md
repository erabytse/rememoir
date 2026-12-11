# Migrating from 0.1.x to 0.2

0.1.x stored memories in a LanceDB directory (default `./rememoir_db`). 0.2 uses one SQLite file.

## Code

```python
# 0.1.x
from erabytse_rememoir import RememoirDB
db = RememoirDB(user_id="alice")
db.add("I prefer short answers", content_type="feedback", context_tags=["style"])
db.search("how should you answer?", k=3)

# 0.2
from erabytse_rememoir import Memory, OllamaEmbedder
mem = Memory("rememoir.db", embedder=OllamaEmbedder("bge-m3"))
mem.add("I prefer short answers", kind="feedback", namespace="alice", tags=["style"])
mem.search("how should you answer?", namespace="alice", limit=3)
```

`RememoirDB` still exists as a deprecated wrapper and writes to `<db_path>/rememoir.sqlite3`.

## Data

Run this once with **0.1.x still installed** (it needs `lancedb`) to dump your memories:

```python
import json, lancedb
tbl = lancedb.connect("./rememoir_db").open_table("memories")
with open("memories.jsonl", "w", encoding="utf-8") as fh:
    for r in tbl.to_arrow().to_pylist():
        if not r["is_active"]:
            continue
        fh.write(json.dumps({
            "id": r["id"], "namespace": r["user_id"], "kind": r["content_type"],
            "content": r["content"], "tags": r["context_tags"] or [], "source": r["source"],
            "occurred_at": r["timestamp"], "importance": 0.0, "meta": {"agent_id": r["agent_id"]},
        }, ensure_ascii=False) + "\n")
```

Then upgrade and import (vectors are recomputed with your new embedder):

```bash
pip install -U erabytse-rememoir
rememoir --db rememoir.db --ollama-model bge-m3 import memories.jsonl
```
