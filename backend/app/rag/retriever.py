"""Retrieval for the two knowledge tools, including the rules on editions (§7.5)."""

import re
from collections.abc import Sequence
from dataclasses import dataclass, field

from app.db.models import CorpusDocument
from app.rag.embedder import Embedder
from app.rag.index import CorpusIndex, Passage
from app.rag.ingest.structure import SUFFIXES, normalize_article_number
from app.rag.sparse import SparseEncoder

MAIN_DOC_TYPE = "tax_code"
DEFAULT_TOP_K = 8


# The code writes these names in full; its annexes do not. Left as they are, the acronyms would
# pull every search towards the annexes.
ACRONYMS = {
    "TVA": "taxe sur la valeur ajoutée",
    "IS": "impôt sur les sociétés",
    "IR": "impôt sur le revenu",
    "ICE": "identifiant commun de l'entreprise",
    "TSAV": "taxe spéciale annuelle sur les véhicules",
    "RAS": "retenue à la source",
}


def expand_acronyms(query: str) -> str:
    """Capitals only ("is" is an English verb), except for "tva", which is unambiguous."""
    query = re.sub(r"\btva\b", "TVA", query)
    return re.sub(rf"\b({'|'.join(ACRONYMS)})\b", lambda m: ACRONYMS[m[1]], query)


class RetrievalError(Exception):
    def __init__(self, code: str, message: str, **details: object) -> None:
        super().__init__(code)
        self.code = code
        self.message = message
        self.details = details


@dataclass(frozen=True)
class ArticleLookup:
    edition: int
    passages: list[Passage] = field(default_factory=list)
    closest: list[str] = field(default_factory=list)


class Retriever:
    def __init__(self, index: CorpusIndex, embedder: Embedder, sparse: SparseEncoder) -> None:
        self.index = index
        self.embedder = embedder
        self.sparse = sparse

    async def search(
        self,
        query: str,
        documents: Sequence[CorpusDocument],
        edition_year: int | None = None,
        doc_type: str | None = None,
        top_k: int = DEFAULT_TOP_K,
    ) -> tuple[int, list[Passage]]:
        edition = self.resolve_edition(documents, edition_year, doc_type)
        self._check_embeddings(documents, edition)
        query = expand_acronyms(query)
        passages = await self.index.hybrid_search(
            await self.embedder.embed_query(query),
            self.sparse.query(query),
            edition_year=edition,
            doc_type=doc_type,
            limit=top_k,
        )
        return edition, passages

    async def get_article(
        self,
        article_number: str,
        documents: Sequence[CorpusDocument],
        edition_year: int | None = None,
    ) -> ArticleLookup:
        edition = self.resolve_edition(documents, edition_year, None)
        number = normalize_article_number(article_number)
        # "Article 7" without further detail means the code, not a finance law of the same year.
        in_code = any(d.edition_year == edition and d.doc_type == MAIN_DOC_TYPE for d in documents)
        passages = await self.index.article(number, edition, MAIN_DOC_TYPE if in_code else None)
        if passages:
            return ArticleLookup(edition, passages)
        known = await self.index.article_numbers(edition)
        return ArticleLookup(edition, closest=closest_articles(number, known))

    @staticmethod
    def resolve_edition(
        documents: Sequence[CorpusDocument], requested: int | None, doc_type: str | None
    ) -> int:
        """The requested edition, or the latest one. Never a substitute for a missing edition."""
        candidates = [d for d in documents if doc_type is None or d.doc_type == doc_type]
        years = sorted({d.edition_year for d in candidates}, reverse=True)
        if not years:
            raise RetrievalError(
                "corpus_empty",
                "Aucun document de ce type n'est chargé dans la base.",
                editions_available=[],
            )
        if requested is None:
            # A more recent circular must not hide the code itself.
            code = [d.edition_year for d in candidates if d.doc_type == MAIN_DOC_TYPE]
            return max(code) if code else years[0]
        if requested not in years:
            loaded = ", ".join(str(y) for y in years)
            raise RetrievalError(
                "edition_not_available",
                f"L'édition {requested} n'est pas chargée. Éditions disponibles : {loaded}.",
                editions_available=years,
            )
        return requested

    def _check_embeddings(self, documents: Sequence[CorpusDocument], edition: int) -> None:
        """Vectors of two models are not comparable: fail loudly rather than return noise."""
        models = {d.embedding_model for d in documents if d.edition_year == edition}
        if models != {self.embedder.model}:
            raise RetrievalError(
                "index_outdated",
                "L'index documentaire a été construit avec un autre modèle et doit être "
                "reconstruit par un administrateur.",
            )


def closest_articles(number: str, known: set[str], count: int = 5) -> list[str]:
    """The articles around the place where `number` would be, in the order of the code."""

    def key(article: str) -> tuple[int, int]:
        match = re.match(rf"(\d+)(?: ({SUFFIXES}))?$", article)
        if not match:
            return 10**9, 0
        return int(match[1]), [None, *SUFFIXES.split("|")].index(match[2])

    ordered = sorted(known, key=key)
    place = sum(key(a) < key(number) for a in ordered)
    start = max(0, min(place - (count + 1) // 2, len(ordered) - count))
    return ordered[start : start + count]
