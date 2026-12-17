"""Ingestion: extract → clean → parse → chunk → embed → index → register."""

import hashlib
import logging
from collections.abc import Collection
from dataclasses import dataclass
from datetime import date
from typing import Any

import pymupdf
from pydantic import BaseModel

from app.db.repositories import CorpusRepo
from app.db.session import SessionFactory
from app.llm.base import LLMClient
from app.rag.embedder import Embedder
from app.rag.index import COLLECTION, CorpusIndex
from app.rag.ingest.chunk import Chunk, chunk_units
from app.rag.ingest.extract import (
    ExtractedPage,
    extract_pages,
    lines_from_transcription,
    render_page,
)
from app.rag.ingest.report import build_report
from app.rag.ingest.structure import is_heading, parse_structure
from app.rag.sparse import SparseEncoder
from app.storage import Storage

logger = logging.getLogger(__name__)

TRANSCRIBE = (
    "Transcris intégralement cette page d'un document juridique, sans rien résumer, corriger ni "
    "ajouter. Sépare les paragraphes par une ligne vide et garde chaque titre sur sa propre ligne. "
    "Écris les tableaux en lignes « | cellule | cellule | », en répétant la valeur des cellules "
    "fusionnées. Ignore l'en-tête courant, le numéro de page et les notes de bas de page. "
    "Écris [illisible] pour ce qui ne peut pas être lu."
)


class Transcription(BaseModel):
    text: str


@dataclass(frozen=True)
class DocumentInfo:
    doc_id: str
    title: str
    doc_type: str
    edition_year: int
    language: str = "fr"
    source_url: str | None = None
    effective_from: date | None = None
    effective_to: date | None = None

    @property
    def short_name(self) -> str:
        return self.doc_id.replace("_", " ")


@dataclass(frozen=True)
class ParsedDocument:
    chunks: list[Chunk]
    report: str
    pages: int = 0
    scanned_pages: tuple[int, ...] = ()
    """Pages that are images without text: nothing of them is in `chunks`."""


@dataclass
class IngestServices:
    session_factory: SessionFactory
    storage: Storage
    index: CorpusIndex
    embedder: Embedder
    sparse: SparseEncoder


async def parse_document(
    pdf: bytes, info: DocumentInfo, llm: LLMClient | None, transcribe: Collection[int] = ()
) -> ParsedDocument:
    """Reads the text of the PDF. The model is only used for the pages named in `transcribe`:
    a scanned page is never sent to it on its own, it is reported in `scanned_pages`."""
    if not pdf.startswith(b"%PDF-"):
        raise ValueError("not a PDF file")
    try:
        pages = extract_pages(pdf)
    except pymupdf.FileDataError as exc:
        raise ValueError("unreadable PDF file") from exc
    if transcribe:
        if llm is None:
            raise ValueError("transcribing pages needs LLM_PROVIDER=gemini")
        for page in pages:
            if page.number in transcribe:
                await _transcribe(pdf, page, llm)
    units = parse_structure(pages)
    chunks = chunk_units(units)
    return ParsedDocument(
        chunks,
        build_report(f"{info.title} ({info.doc_id})", pages, units, chunks),
        len(pages),
        tuple(p.number for p in pages if p.kind == "unreadable"),
    )


async def _transcribe(pdf: bytes, page: ExtractedPage, llm: LLMClient) -> None:
    result = await llm.read_document(
        instruction=TRANSCRIBE,
        data=render_page(pdf, page.number),
        mime_type="image/png",
        schema=Transcription,
    )
    page.lines = lines_from_transcription(result.text, page.number)
    for line in page.lines:
        # Bold marks headings in the parser; a transcription does not carry it.
        line.bold = line.kind == "text" and (is_heading(line.text) or line.text.isupper())
    page.kind = "text"
    page.transcribed = True
    page.tables = sum(line.kind == "table" for line in page.lines)


def chunk_payload(chunk: Chunk, info: DocumentInfo, embedding_model: str) -> dict[str, Any]:
    return {
        "doc_id": info.doc_id,
        "doc_type": info.doc_type,
        "title": info.title,
        "edition_year": info.edition_year,
        "effective_from": info.effective_from.isoformat() if info.effective_from else None,
        "effective_to": info.effective_to.isoformat() if info.effective_to else None,
        "language": info.language,
        "hierarchy": chunk.hierarchy,
        "article_number": chunk.article_number,
        "article_label": chunk.article_label,
        "article_title": chunk.article_title,
        "paragraph_path": chunk.paragraph_path,
        "page_start": chunk.page_start,
        "page_end": chunk.page_end,
        "chunk_index": chunk.chunk_index,
        "text": chunk.text,
        "context": chunk.context,
        "footnotes": chunk.footnotes,
        "is_annex": chunk.is_annex,
        "source_url": info.source_url,
        "embedding_model": embedding_model,
    }


async def index_document(
    pdf: bytes,
    info: DocumentInfo,
    parsed: ParsedDocument,
    services: IngestServices,
    collection: str = COLLECTION,
) -> None:
    if not parsed.chunks:
        raise ValueError("no text was extracted; nothing to index")
    # The breadcrumb is the embedding's title and the first line of the keyword-indexed text.
    titles = [c.breadcrumb(info.short_name) for c in parsed.chunks]
    bodies = [c.body() for c in parsed.chunks]
    texts = [f"{title}\n{body}" for title, body in zip(titles, bodies, strict=True)]
    await services.index.ensure_collection(services.embedder.dimensions, collection)
    dense = await services.embedder.embed_documents(titles, bodies)
    payloads = [chunk_payload(c, info, services.embedder.model) for c in parsed.chunks]

    digest = hashlib.sha256(pdf).hexdigest()
    storage_key = f"corpus/{info.doc_id}/{digest[:16]}.pdf"
    await services.storage.put(storage_key, pdf, "application/pdf")
    await services.index.replace_document(
        info.doc_id, payloads, dense, services.sparse.documents(texts), collection
    )
    async with services.session_factory() as db:
        await CorpusRepo(db).upsert(
            id=info.doc_id,
            title=info.title,
            doc_type=info.doc_type,
            edition_year=info.edition_year,
            effective_from=info.effective_from,
            effective_to=info.effective_to,
            language=info.language,
            source_url=info.source_url,
            sha256=digest,
            storage_key=storage_key,
            chunk_count=len(parsed.chunks),
            embedding_model=services.embedder.model,
        )
        await db.commit()
    logger.info("ingested", extra={"doc_id": info.doc_id, "chunks": len(parsed.chunks)})
