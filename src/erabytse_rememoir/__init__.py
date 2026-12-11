"""Rememoir: local-first memory for AI agents. One SQLite file, hybrid search, real forgetting."""

from ._util import norm_key
from .compat import RememoirDB
from .core import Memory
from .embedders import Embedder, EmbedderError, HashEmbedder, OllamaEmbedder, SentenceTransformerEmbedder
from .models import Hit, Record

__version__ = "0.2.0"

__all__ = [
    "Embedder",
    "EmbedderError",
    "HashEmbedder",
    "Hit",
    "Memory",
    "OllamaEmbedder",
    "Record",
    "RememoirDB",
    "SentenceTransformerEmbedder",
    "__version__",
    "norm_key",
]
