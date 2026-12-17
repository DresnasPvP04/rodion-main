"""Qdrant collection: schema, writes and the two kinds of read (hybrid search, payload filter)."""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from qdrant_client import AsyncQdrantClient, models
from qdrant_client.http.exceptions import ApiException, UnexpectedResponse

from app.core.config import Settings

IndexUnavailable = ApiException
"""Qdrant cannot be reached, or it refused the request."""

COLLECTION = "fiscal_corpus_v1"
NAMESPACE = uuid.UUID("5b0f7c55-9a53-4e0a-9f0c-0d6f2f1a7c11")
PREFETCH = 30
RRF_K = 60  # Qdrant's own default is 2, which lets the first rank of one list dominate.
_KEYWORD = models.PayloadSchemaType.KEYWORD
PAYLOAD_INDEXES = {
    "doc_id": _KEYWORD,
    "doc_type": _KEYWORD,
    "edition_year": models.PayloadSchemaType.INTEGER,
    "article_number": _KEYWORD,
    "language": _KEYWORD,
    "chunk_index": models.PayloadSchemaType.INTEGER,
}


class IndexMismatchError(RuntimeError):
    """The collection was built with other embedding settings."""


@dataclass(frozen=True)
class Passage:
    """A chunk as stored in Qdrant."""

    chunk_id: str
    payload: dict[str, Any]

    @property
    def location(self) -> str:
        """Where the passage is, for people: "article 99-B, p. 178-181"."""
        p = self.payload
        if p["article_number"]:
            path = f"-{p['paragraph_path']}" if p["paragraph_path"] else ""
            place = f"article {p['article_number']}{path}"
        else:
            place = ", ".join([*p["hierarchy"][-2:], *filter(None, [p["article_label"]])])
        start, end = p["page_start"], p["page_end"]
        return f"{place}, p. {start}{f'-{end}' if end != start else ''}"


def point_id(doc_id: str, chunk_index: int) -> str:
    return str(uuid.uuid5(NAMESPACE, f"{doc_id}:{chunk_index}"))


def make_qdrant(settings: Settings) -> AsyncQdrantClient:
    if settings.qdrant_url == ":memory:":
        return AsyncQdrantClient(location=":memory:")
    key = settings.qdrant_api_key.get_secret_value() if settings.qdrant_api_key else None
    return AsyncQdrantClient(
        url=settings.qdrant_url, api_key=key, timeout=20, check_compatibility=False
    )


def _match(key: str, value: str | int) -> models.FieldCondition:
    return models.FieldCondition(key=key, match=models.MatchValue(value=value))


class CorpusIndex:
    def __init__(self, client: AsyncQdrantClient, alias: str) -> None:
        self.client = client
        self.alias = alias

    async def ping(self) -> None:
        await self.client.get_collections()

    async def ensure_collection(self, dimensions: int, name: str = COLLECTION) -> None:
        """Create the collection if needed, and the alias if it does not exist yet."""
        if not await self.client.collection_exists(name):
            await self.client.create_collection(
                name,
                vectors_config={
                    "dense": models.VectorParams(size=dimensions, distance=models.Distance.COSINE)
                },
                sparse_vectors_config={
                    "sparse": models.SparseVectorParams(modifier=models.Modifier.IDF)
                },
            )
            for field, schema in PAYLOAD_INDEXES.items():
                await self.client.create_payload_index(name, field, field_schema=schema)
        info = await self.client.get_collection(name)
        vectors = info.config.params.vectors
        assert isinstance(vectors, dict)
        if vectors["dense"].size != dimensions:
            raise IndexMismatchError(
                f"Collection {name} holds vectors of {vectors['dense'].size} dimensions, but "
                f"EMBEDDING_DIMENSIONS={dimensions}. Build a new collection (docs/RUNBOOK.md)."
            )
        aliases = (await self.client.get_aliases()).aliases
        if not any(a.alias_name == self.alias for a in aliases):
            await self.switch_alias(name)

    async def switch_alias(self, name: str) -> None:
        existing = (await self.client.get_aliases()).aliases
        operations: list[Any] = [
            models.DeleteAliasOperation(delete_alias=models.DeleteAlias(alias_name=self.alias))
            for a in existing
            if a.alias_name == self.alias
        ]
        operations.append(
            models.CreateAliasOperation(
                create_alias=models.CreateAlias(collection_name=name, alias_name=self.alias)
            )
        )
        await self.client.update_collection_aliases(change_aliases_operations=operations)

    async def replace_document(
        self,
        doc_id: str,
        payloads: Sequence[dict[str, Any]],
        dense: Sequence[list[float]],
        sparse: Sequence[models.SparseVector],
        name: str = COLLECTION,
    ) -> None:
        """Write the document's points, then remove those left over from a longer version."""
        points = [
            models.PointStruct(
                id=point_id(doc_id, p["chunk_index"]), payload=p, vector={"dense": d, "sparse": s}
            )
            for p, d, s in zip(payloads, dense, sparse, strict=True)
        ]
        for start in range(0, len(points), 100):
            await self.client.upsert(name, points[start : start + 100], wait=True)
        stale = models.Filter(
            must=[
                _match("doc_id", doc_id),
                models.FieldCondition(key="chunk_index", range=models.Range(gte=len(points))),
            ]
        )
        await self.client.delete(name, models.FilterSelector(filter=stale), wait=True)

    async def get(self, chunk_id: str) -> Passage | None:
        try:
            points = await self.client.retrieve(self.alias, [chunk_id], with_payload=True)
        except UnexpectedResponse as exc:
            if exc.status_code != 404:
                raise
            return None  # nothing has been indexed yet
        except ValueError:
            return None  # the same, from the in-memory client used in tests
        return Passage(str(points[0].id), points[0].payload or {}) if points else None

    async def hybrid_search(
        self,
        dense: list[float],
        sparse: models.SparseVector,
        *,
        edition_year: int,
        doc_type: str | None,
        limit: int,
    ) -> list[Passage]:
        conditions: list[Any] = [_match("edition_year", edition_year)]
        if doc_type:
            conditions.append(_match("doc_type", doc_type))
        where = models.Filter(must=conditions)
        prefetch = [models.Prefetch(query=dense, using="dense", limit=PREFETCH, filter=where)]
        if sparse.indices:  # empty when the query holds only stop words
            prefetch.append(
                models.Prefetch(query=sparse, using="sparse", limit=PREFETCH, filter=where)
            )
        response = await self.client.query_points(
            self.alias,
            prefetch=prefetch,
            query=models.RrfQuery(rrf=models.Rrf(k=RRF_K)),
            limit=limit,
            with_payload=True,
        )
        return [Passage(str(p.id), p.payload or {}) for p in response.points]

    async def article(
        self, article_number: str, edition_year: int, doc_type: str | None
    ) -> list[Passage]:
        conditions: list[Any] = [
            _match("article_number", article_number),
            _match("edition_year", edition_year),
        ]
        if doc_type:
            conditions.append(_match("doc_type", doc_type))
        points = await self._scroll(models.Filter(must=conditions), True)
        passages = [Passage(str(p.id), p.payload or {}) for p in points]
        return sorted(passages, key=lambda p: (p.payload["doc_id"], p.payload["chunk_index"]))

    async def article_numbers(self, edition_year: int) -> set[str]:
        where = models.Filter(must=[_match("edition_year", edition_year)])
        points = await self._scroll(where, ["article_number"])
        return {n for p in points if (n := (p.payload or {}).get("article_number"))}

    async def _scroll(self, where: models.Filter, payload: bool | list[str]) -> list[Any]:
        points: list[Any] = []
        offset: Any = None
        while True:
            page, offset = await self.client.scroll(
                self.alias, scroll_filter=where, limit=500, offset=offset, with_payload=payload
            )
            points.extend(page)
            if offset is None:
                return points
