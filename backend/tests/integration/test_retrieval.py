import os
import uuid
from dataclasses import replace

import pytest
from sqlalchemy import select

from app.db.models import CorpusDocument
from app.db.repositories import CorpusRepo
from app.fixtures import TEST_CORPUS, make_test_corpus
from app.rag.index import COLLECTION, CorpusIndex, make_qdrant
from app.rag.ingest.pipeline import index_document, parse_document
from app.rag.retriever import RetrievalError, closest_articles, expand_acronyms


@pytest.fixture(params=["memory", "server"])
async def services(request, services):
    """In-memory client, and a real server when QDRANT_TEST_URL is set."""
    if request.param == "server":
        url = os.environ.get("QDRANT_TEST_URL")
        if not url:
            pytest.skip("QDRANT_TEST_URL is not set")
        services.settings.qdrant_url = url
        alias = f"test_{uuid.uuid4().hex}"
        services.index = CorpusIndex(make_qdrant(services.settings), alias)
        services.retriever.index = services.index
        await services.index.client.delete_collection(f"{COLLECTION}_test")
        original = services.index.ensure_collection

        async def ensure(dimensions, name=COLLECTION):
            await original(dimensions, f"{COLLECTION}_test")

        original_replace = services.index.replace_document

        async def replace_document(doc_id, payloads, dense, sparse, name=COLLECTION):
            await original_replace(doc_id, payloads, dense, sparse, f"{COLLECTION}_test")

        services.index.ensure_collection = ensure
        services.index.replace_document = replace_document
        yield services
        await services.index.client.delete_collection(f"{COLLECTION}_test")
    else:
        yield services


async def documents(services):
    async with services.session_factory() as db:
        return await CorpusRepo(db).all()


async def all_ids(services):
    points, _ = await services.index.client.scroll(services.index.alias, limit=1000)
    return sorted(str(p.id) for p in points)


async def search(services, query, **kwargs):
    return await services.retriever.search(query, await documents(services), **kwargs)


@pytest.mark.parametrize(
    ("query", "article"),
    [
        ("exonération des licornes naines", "9001 bis"),
        ("tarif taxe dragon grand petit", "9003"),
        ("obligations des gardiens de dragons registre coffre", "9004"),
        ("definition licorne corne", "1"),  # without accents
    ],
)
async def test_hybrid_ranking(corpus, query, article):
    edition, passages = await search(corpus, query)
    assert edition == 1999
    assert article in [p.payload["article_number"] for p in passages[:2]]


async def test_top_k_and_stopword_query(corpus):
    assert len((await search(corpus, "licornes", top_k=3))[1]) == 3
    assert (await search(corpus, "de la et"))[1]


async def test_edition_filter_never_substitutes(corpus):
    with pytest.raises(RetrievalError) as error:
        await search(corpus, "licornes", edition_year=2025)
    assert error.value.code == "edition_not_available"
    assert error.value.details == {"editions_available": [1999]}


async def test_two_editions_are_kept_apart(corpus):
    pdf = make_test_corpus(long_article_items=4)
    info = replace(TEST_CORPUS, doc_id="TEST_2000", edition_year=2000)
    await index_document(pdf, info, await parse_document(pdf, info, None), corpus.ingest())
    edition, passages = await search(corpus, "licornes")
    assert edition == 2000  # the latest by default
    assert {p.payload["edition_year"] for p in passages} == {2000}
    _, passages = await search(corpus, "licornes", edition_year=1999)
    assert {p.payload["edition_year"] for p in passages} == {1999}


async def test_get_article(corpus):
    docs = await documents(corpus)
    found = await corpus.retriever.get_article("Article 9004", docs)
    assert len(found.passages) > 1
    indexes = [p.payload["chunk_index"] for p in found.passages]
    assert indexes == sorted(indexes)
    assert {p.payload["article_number"] for p in found.passages} == {"9004"}
    # The decree in the annex has its own article 9001: it must not be mixed in.
    found = await corpus.retriever.get_article("9001", docs)
    assert [p.payload["is_annex"] for p in found.passages] == [False]


async def test_get_article_not_found_gives_neighbours(corpus):
    found = await corpus.retriever.get_article("9002 bis", await documents(corpus))
    assert found.passages == []
    assert "9002" in found.closest


def test_closest_articles():
    known = {"1", "19", "19 bis", "20", "21", "100"}
    assert closest_articles("20 ter", known, 3) == ["19 bis", "20", "21"]
    assert closest_articles("500", known, 2) == ["21", "100"]
    assert closest_articles("1", {"2"}, 3) == ["2"]


async def test_ingestion_is_idempotent(corpus, test_pdf, parsed):
    before = await all_ids(corpus)
    await index_document(test_pdf, TEST_CORPUS, parsed, corpus.ingest())
    assert await all_ids(corpus) == before
    assert len(before) == len(parsed.chunks)


async def test_changed_file_replaces_and_removes_stale_points(corpus, parsed):
    pdf = make_test_corpus(long_article_items=4)
    shorter = await parse_document(pdf, TEST_CORPUS, None)
    assert len(shorter.chunks) < len(parsed.chunks)
    await index_document(pdf, TEST_CORPUS, shorter, corpus.ingest())
    assert len(await all_ids(corpus)) == len(shorter.chunks)
    async with corpus.session_factory() as db:
        [row] = (await db.scalars(select(CorpusDocument))).all()
    assert row.chunk_count == len(shorter.chunks)
    assert (await corpus.storage.get(row.storage_key)) == pdf


async def test_empty_corpus(services):
    with pytest.raises(RetrievalError) as error:
        await search(services, "licornes")
    assert error.value.code == "corpus_empty"


async def test_index_of_another_model_is_refused(corpus):
    corpus.embedder.model = "another-model"
    with pytest.raises(RetrievalError) as error:
        await search(corpus, "licornes")
    assert error.value.code == "index_outdated"


def test_acronyms():
    assert expand_acronyms("taux de TVA, tva") == (
        "taux de taxe sur la valeur ajoutée, taxe sur la valeur ajoutée"
    )
    assert expand_acronyms("what is the IS rate") == "what is the impôt sur les sociétés rate"
    assert expand_acronyms("ISTVA") == "ISTVA"
