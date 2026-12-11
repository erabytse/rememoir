"""Data types returned by Rememoir. Plain dataclasses, no third-party dependency."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class Record:
    """One memory: a note, a photo description, an invoice, a conversation turn...

    ``content`` is what gets indexed (full text + embedding).
    ``meta`` is free JSON for application data (file path, amount, EXIF...).
    """

    id: str
    namespace: str
    kind: str
    content: str
    title: str = ""
    tags: List[str] = field(default_factory=list)
    people: List[str] = field(default_factory=list)
    source: str = "user"
    occurred_at: Optional[str] = None  # when the thing happened (ISO 8601)
    created_at: str = ""
    updated_at: str = ""
    expires_at: Optional[str] = None
    importance: float = 0.0  # moved by reinforce(); used as a ranking boost
    meta: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "namespace": self.namespace,
            "kind": self.kind,
            "content": self.content,
            "title": self.title,
            "tags": list(self.tags),
            "people": list(self.people),
            "source": self.source,
            "occurred_at": self.occurred_at,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "expires_at": self.expires_at,
            "importance": self.importance,
            "meta": dict(self.meta),
        }


@dataclass
class Hit:
    """A search result: the record, a fused score, and which retrievers found it."""

    record: Record
    score: float
    matched_by: List[str] = field(default_factory=list)  # "keyword", "vector", "filter"

    def to_dict(self) -> Dict[str, Any]:
        return {"score": self.score, "matched_by": list(self.matched_by), **self.record.to_dict()}
