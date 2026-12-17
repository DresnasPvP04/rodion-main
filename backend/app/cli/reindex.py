"""Rebuild the Qdrant index from the originals kept in storage.

    python -m app.cli.reindex                                       # same collection, in place
    python -m app.cli.reindex --collection fiscal_corpus_v2 --switch-alias

Use the second form after changing the embedding model, its dimensions or the chunking: the old
collection keeps serving until the new one is complete.
"""

import argparse

from app.cli.common import run_cli
from app.db.repositories import CorpusRepo
from app.rag.index import COLLECTION
from app.rag.ingest.pipeline import DocumentInfo, index_document, parse_document
from app.services import Services


def main() -> None:
    parser = argparse.ArgumentParser(description="Rebuild the vector index from stored originals.")
    parser.add_argument("--collection", default=COLLECTION)
    parser.add_argument("--switch-alias", action="store_true")
    args = parser.parse_args()

    async def run(services: Services) -> int:
        async with services.session_factory() as db:
            documents = await CorpusRepo(db).all()
        if not documents:
            print("No document is registered. Use app.cli.ingest first.")
            return 1
        for d in documents:
            info = DocumentInfo(
                doc_id=d.id,
                title=d.title,
                doc_type=d.doc_type,
                edition_year=d.edition_year,
                language=d.language,
                source_url=d.source_url,
                effective_from=d.effective_from,
                effective_to=d.effective_to,
            )
            pdf = await services.storage.get(d.storage_key)
            parsed = await parse_document(pdf, info, None)
            await index_document(pdf, info, parsed, services.ingest(), args.collection)
            print(f"{d.id}: {len(parsed.chunks)} chunks")
        if args.switch_alias:
            await services.index.switch_alias(args.collection)
            print(f"Alias {services.index.alias} now points to {args.collection}.")
        return 0

    run_cli(run)


if __name__ == "__main__":
    main()
