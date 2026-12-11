"""Backward compatibility with the 0.1.x API (``RememoirDB``). Deprecated."""

from __future__ import annotations

import os
import warnings
from typing import List, Optional

from .core import Memory
from .embedders import Embedder
from .models import Record


class RememoirDB:
    """0.1.x-style wrapper: one ``user_id`` = one namespace.

    The 0.1.x LanceDB data is NOT migrated automatically (see docs/MIGRATION.md).
    """

    def __init__(self, user_id: str, db_path: str = "./rememoir_db", embedder: Optional[Embedder] = None):
        warnings.warn(
            "RememoirDB is deprecated; use erabytse_rememoir.Memory", DeprecationWarning, stacklevel=2
        )
        if not os.path.splitext(db_path)[1]:  # old API took a directory
            db_path = os.path.join(db_path, "rememoir.sqlite3")
        self.user_id = user_id
        self._mem = Memory(db_path, embedder=embedder)

    def add(self, content: str, content_type: str = "note", source: str = "user",
            context_tags: Optional[List[str]] = None, **_ignored) -> str:
        return self._mem.add(content, kind=content_type, namespace=self.user_id,
                             source=source, tags=context_tags)

    def search(self, query: str, k: int = 3, content_types: Optional[List[str]] = None,
               context_tags: Optional[List[str]] = None) -> List[Record]:
        hits = self._mem.search(query, limit=k, namespace=self.user_id,
                                kinds=content_types, tags_all=context_tags)
        return [h.record for h in hits]
