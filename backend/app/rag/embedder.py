"""Dense embeddings."""

import hashlib
import math
import re
import sqlite3
import unicodedata
from array import array
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Protocol

from google import genai
from google.genai import types

from app.core.config import Settings
from app.llm.gemini import with_retries

BATCH_SIZE = 50
Vector = list[float]


class Embedder(Protocol):
    model: str
    dimensions: int

    async def embed_documents(
        self, titles: Sequence[str], texts: Sequence[str]
    ) -> list[Vector]: ...

    async def embed_query(self, query: str) -> Vector: ...


class EmbeddingCache:
    """Document vectors already paid for, in one SQLite file, keyed by model, size and text.

    Ingestion writes each batch here as it comes back. A run stopped by a quota resumes where it
    stopped, and ingesting a document again only embeds the passages that changed."""

    def __init__(self, path: str) -> None:
        self.path = Path(path)
        self._db: sqlite3.Connection | None = None

    def _connection(self) -> sqlite3.Connection:
        if self._db is None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._db = sqlite3.connect(self.path)
            self._db.execute(
                "CREATE TABLE IF NOT EXISTS vectors (key TEXT PRIMARY KEY, vector BLOB)"
            )
        return self._db

    def get(self, keys: Sequence[str]) -> dict[str, Vector]:
        db = self._connection()
        found: dict[str, Vector] = {}
        for key in keys:
            row = db.execute("SELECT vector FROM vectors WHERE key = ?", (key,)).fetchone()
            if row:
                found[key] = array("d", row[0]).tolist()
        return found

    def put(self, vectors: dict[str, Vector]) -> None:
        with self._connection() as db:
            db.executemany(
                "INSERT OR REPLACE INTO vectors VALUES (?, ?)",
                [(key, array("d", vector).tobytes()) for key, vector in vectors.items()],
            )


class GeminiEmbedder:
    """`gemini-embedding-2` takes its task as a prefix in the text (it has no `task_type`) and
    merges a plain list of strings into one vector, so each text goes in its own Content."""

    def __init__(
        self, api_key: str, model: str, dimensions: int, cache: EmbeddingCache | None = None
    ) -> None:
        self.model = model
        self.dimensions = dimensions
        self.cache = cache
        self.progress: Callable[[int, int], None] | None = None
        """Called with (texts embedded so far, total) after each batch of a document."""
        self.client = genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=60_000))

    def _key(self, prompt: str) -> str:
        return hashlib.sha256(f"{self.model}\n{self.dimensions}\n{prompt}".encode()).hexdigest()

    async def embed_documents(self, titles: Sequence[str], texts: Sequence[str]) -> list[Vector]:
        prompts = [f"title: {t} | text: {x}" for t, x in zip(titles, texts, strict=True)]
        keys = [self._key(p) for p in prompts]
        known = self.cache.get(keys) if self.cache else {}
        missing = list(dict.fromkeys(k for k in keys if k not in known))
        prompt_of = dict(zip(keys, prompts, strict=True))
        for start in range(0, len(missing), BATCH_SIZE):
            batch = missing[start : start + BATCH_SIZE]
            fresh = dict(zip(batch, await self._embed([prompt_of[k] for k in batch]), strict=True))
            if self.cache:
                self.cache.put(fresh)
            known |= fresh
            if self.progress:
                self.progress(len(prompts) - len(missing) + start + len(batch), len(prompts))
        return [known[k] for k in keys]

    async def embed_query(self, query: str) -> Vector:
        return (await self._embed([f"task: search result | query: {query}"]))[0]

    async def _embed(self, prompts: list[str]) -> list[Vector]:
        async def call() -> types.EmbedContentResponse:
            return await self.client.aio.models.embed_content(
                model=self.model,
                contents=[types.Content(parts=[types.Part(text=p)]) for p in prompts],
                config=types.EmbedContentConfig(output_dimensionality=self.dimensions),
            )

        result = await with_retries(call)
        vectors = [list(e.values or []) for e in result.embeddings or []]
        if len(vectors) != len(prompts) or any(len(v) != self.dimensions for v in vectors):
            raise RuntimeError(
                f"{self.model}: expected {len(prompts)} vectors of {self.dimensions} dimensions, "
                f"got {len(vectors)} of {sorted({len(v) for v in vectors})}"
            )
        return vectors


class FakeEmbedder:
    """Deterministic hashed bag of character trigrams. Similar spelling gives similar vectors,
    which is enough to exercise hybrid search offline. It knows nothing about meaning."""

    model = "fake-trigram"

    def __init__(self, dimensions: int) -> None:
        self.dimensions = dimensions

    async def embed_documents(self, titles: Sequence[str], texts: Sequence[str]) -> list[Vector]:
        return [self._vector(f"{t} {x}") for t, x in zip(titles, texts, strict=True)]

    async def embed_query(self, query: str) -> Vector:
        return self._vector(query)

    def _vector(self, text: str) -> Vector:
        folded = unicodedata.normalize("NFKD", text.lower()).encode("ascii", "ignore").decode()
        vector = [0.0] * self.dimensions
        for word in re.findall(r"\w{3,}", folded):
            for i in range(len(word) - 2):
                digest = hashlib.blake2b(word[i : i + 3].encode(), digest_size=8).digest()
                vector[int.from_bytes(digest) % self.dimensions] += 1.0
        norm = math.sqrt(sum(v * v for v in vector))
        if not norm:
            vector[0] = norm = 1.0
        return [v / norm for v in vector]


def make_embedder(settings: Settings) -> Embedder:
    if settings.llm_provider == "fake":
        return FakeEmbedder(settings.embedding_dimensions)
    assert settings.gemini_api_key and settings.embedding_model
    cache = settings.embedding_cache_path
    return GeminiEmbedder(
        settings.gemini_api_key.get_secret_value(),
        settings.embedding_model,
        settings.embedding_dimensions,
        EmbeddingCache(cache) if cache else None,
    )
