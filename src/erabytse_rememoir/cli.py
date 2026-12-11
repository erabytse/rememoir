"""Command line: inspect and manage a memory file without writing code.

    rememoir --db family.db add "Facture EDF janvier 145 EUR" --kind invoice --tag edf --date 2024-01-15
    rememoir --db family.db search "électricité" --kind invoice
    rememoir --db family.db stats
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import List, Optional

from . import __version__
from .core import Memory
from .embedders import OllamaEmbedder


def _mem(args) -> Memory:
    emb = OllamaEmbedder(args.ollama_model, url=args.ollama_url) if args.ollama_model else None
    return Memory(args.db, embedder=emb)


def main(argv: Optional[List[str]] = None) -> int:
    p = argparse.ArgumentParser(prog="rememoir", description="Local-first memory for AI agents")
    p.add_argument("--version", action="version", version=f"rememoir {__version__}")
    p.add_argument("--db", default="rememoir.db", help="SQLite file (default: rememoir.db)")
    p.add_argument("--ollama-model", help="enable semantic search with this Ollama embedding model (e.g. bge-m3)")
    p.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    sub = p.add_subparsers(dest="cmd", required=True)

    a = sub.add_parser("add", help="store a memory")
    a.add_argument("content")
    a.add_argument("--kind", default="note")
    a.add_argument("--ns", default="default", help="namespace")
    a.add_argument("--title", default="")
    a.add_argument("--tag", action="append", default=[])
    a.add_argument("--person", action="append", default=[])
    a.add_argument("--date", help="when it happened (ISO 8601)")
    a.add_argument("--expires", help="auto-forget after this date")

    s = sub.add_parser("search", help="hybrid search")
    s.add_argument("query", nargs="?", default="")
    s.add_argument("--ns", action="append")
    s.add_argument("--kind", action="append")
    s.add_argument("--tag", action="append")
    s.add_argument("--person", action="append")
    s.add_argument("--since")
    s.add_argument("--until")
    s.add_argument("-n", "--limit", type=int, default=10)
    s.add_argument("--json", action="store_true")

    f = sub.add_parser("forget", help="hard-delete a memory by id")
    f.add_argument("id")

    sub.add_parser("stats", help="counts and index status")
    sub.add_parser("prune", help="delete expired memories")
    sub.add_parser("reindex", help="compute missing vectors (needs --ollama-model)")
    e = sub.add_parser("export", help="export to JSONL")
    e.add_argument("path")
    i = sub.add_parser("import", help="import from JSONL")
    i.add_argument("path")

    args = p.parse_args(argv)
    with _mem(args) as mem:
        if args.cmd == "add":
            print(mem.add(args.content, kind=args.kind, namespace=args.ns, title=args.title, tags=args.tag,
                          people=args.person, occurred_at=args.date, expires_at=args.expires))
        elif args.cmd == "search":
            hits = mem.search(args.query, limit=args.limit, namespaces=args.ns, kinds=args.kind,
                              tags_all=args.tag, people_any=args.person, since=args.since, until=args.until)
            if args.json:
                print(json.dumps([h.to_dict() for h in hits], ensure_ascii=False, indent=2))
            for h in [] if args.json else hits:
                r = h.record
                when = (r.occurred_at or "")[:10]
                print(f"{h.score:.4f}  [{r.kind}] {when}  {r.title or r.content[:70]}  ({r.id[:8]}, {'+'.join(h.matched_by)})")
            if not hits and not args.json:
                print("no match", file=sys.stderr)
        elif args.cmd == "forget":
            print("forgotten" if mem.forget(args.id) else "not found")
        elif args.cmd == "stats":
            print(json.dumps(mem.stats(), indent=2))
        elif args.cmd == "prune":
            print(mem.prune())
        elif args.cmd == "reindex":
            print(mem.reindex())
        elif args.cmd == "export":
            print(mem.export_jsonl(args.path))
        elif args.cmd == "import":
            print(mem.import_jsonl(args.path))
    return 0
