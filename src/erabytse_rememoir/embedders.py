"""Pluggable embedders.

Rememoir works without any embedder (keyword search only). Plug one in to add
semantic recall. Every embedder exposes:

    name: str        -- stored with each vector, so a model change is detected
    embed(texts) -> list[list[float]]
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import urllib.error
import urllib.request
from collections.abc import Sequence
from typing import Protocol, runtime_checkable


class EmbedderError(RuntimeError):
    """Raised when an embedder cannot produce vectors (service down, bad model...)."""


@runtime_checkable
class Embedder(Protocol):
    name: str

    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


class OllamaEmbedder:
    """Embeddings from a local Ollama server (no extra Python dependency).

    Recommended multilingual models (French, German, English...):
      - ``bge-m3``             (1024 dims, best quality, ~1.2 GB)
      - ``nomic-embed-text``   (768 dims, lighter, English-centric)

    Pull the model once:  ``ollama pull bge-m3``
    """

    def __init__(
        self,
        model: str = "bge-m3",
        url: str = "http://127.0.0.1:11434",
        timeout: float = 60.0,
        batch_size: int = 32,
    ) -> None:
        self.model = model
        self.url = url.rstrip("/")
        self.timeout = timeout
        self.batch_size = batch_size
        self.name = f"ollama:{model}"

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(texts), self.batch_size):
            chunk = list(texts[i : i + self.batch_size])
            payload = json.dumps({"model": self.model, "input": chunk}).encode()
            req = urllib.request.Request(
                f"{self.url}/api/embed",
                data=payload,
                headers={"Content-Type": "application/json"},
            )
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    data = json.loads(resp.read())
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                raise EmbedderError(f"Ollama unreachable at {self.url}: {exc}") from exc
            vectors = data.get("embeddings")
            if not vectors or len(vectors) != len(chunk):
                raise EmbedderError(f"Unexpected Ollama response for model {self.model!r}")
            out.extend(vectors)
        return out


class SentenceTransformerEmbedder:
    """In-process embeddings (``pip install erabytse-rememoir[st]``).

    Heavier (pulls PyTorch). The model is downloaded once, then works offline.
    Default is multilingual; the old default ``all-MiniLM-L6-v2`` is English-only.
    """

    def __init__(self, model: str = "paraphrase-multilingual-MiniLM-L12-v2") -> None:
        try:
            from sentence_transformers import SentenceTransformer
        except ImportError as exc:  # pragma: no cover - optional dependency
            raise EmbedderError(
                "sentence-transformers is not installed: pip install erabytse-rememoir[st]"
            ) from exc
        self._model = SentenceTransformer(model)
        self.name = f"st:{model}"

    def embed(self, texts: Sequence[str]) -> list[list[float]]:  # pragma: no cover
        return [list(map(float, v)) for v in self._model.encode(list(texts))]


_WORD = re.compile(r"\w+", re.UNICODE)


class HashEmbedder:
    """Deterministic hashed bag-of-words. FOR TESTS AND DEMOS ONLY.

    It captures word overlap, not meaning. It exists so the test-suite and CI
    never download a model.
    """

    def __init__(self, dim: int = 256) -> None:
        self.dim = dim
        self.name = f"hash:{dim}"

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        out = []
        for text in texts:
            vec = [0.0] * self.dim
            for word in _WORD.findall(text.lower()):
                h = int(hashlib.blake2b(word.encode(), digest_size=8).hexdigest(), 16)
                vec[h % self.dim] += 1.0 if (h >> 63) & 1 else -1.0
            norm = math.sqrt(sum(x * x for x in vec)) or 1.0
            out.append([x / norm for x in vec])
        return out
