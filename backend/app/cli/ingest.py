"""Load one official document into the knowledge base.

    python -m app.cli.ingest corpus/CGI-2026-FR.pdf --doc-id CGI_2026 --edition-year 2026 \\
        --doc-type tax_code --title "Code Général des Impôts"

Read the parse report before trusting the result. `--dry-run` stops after the report.

Only the text of the PDF is read. A document with scanned pages (images without text) is refused:
`--skip-scanned-pages` indexes the rest, `--transcribe-pages` has the model read the pages named.
"""

import argparse
import re
from datetime import date
from pathlib import Path

from app.cli.common import argument_text, run_cli
from app.core.config import get_settings
from app.llm.base import LLMError
from app.rag.embedder import GeminiEmbedder
from app.rag.index import COLLECTION
from app.rag.ingest.pipeline import DocumentInfo, index_document, parse_document
from app.services import Services
from app.storage import make_storage


def page_list(text: str) -> set[int]:
    pages: set[int] = set()
    for part in text.split(","):
        first, _, last = part.partition("-")
        pages.update(range(int(first), int(last or first) + 1))
    return pages


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Ingest an official document (PDF).")
    parser.add_argument(
        "file", type=argument_text,
        help="path to the PDF, or storage:<key> to read it from the bucket",
    )  # fmt: skip
    parser.add_argument("--doc-id", required=True, help="stable identifier, e.g. CGI_2026")
    parser.add_argument("--edition-year", required=True, type=int)
    parser.add_argument(
        "--doc-type",
        required=True,
        choices=["tax_code", "finance_law", "law", "circular", "decree"],
    )
    parser.add_argument(
        "--title", type=argument_text, help="shown in citations; default: the doc id"
    )
    parser.add_argument("--language", default="fr")
    parser.add_argument("--source-url")
    parser.add_argument("--effective-from", type=date.fromisoformat, metavar="YYYY-MM-DD")
    parser.add_argument("--effective-to", type=date.fromisoformat, metavar="YYYY-MM-DD")
    parser.add_argument(
        "--transcribe-pages", type=page_list, default=set(), metavar="12,40-42",
        help="have the model read these pages (uses the text model's quota, one request a page)",
    )  # fmt: skip
    parser.add_argument(
        "--skip-scanned-pages", action="store_true",
        help="index the document without its scanned pages instead of refusing it",
    )  # fmt: skip
    parser.add_argument("--report", type=Path, help="also write the parse report to this file")
    parser.add_argument("--dry-run", action="store_true", help="parse and report, index nothing")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", args.doc_id):
        raise SystemExit("error: --doc-id may only contain letters, digits, _ and -")

    async def run(services: Services) -> int:
        if args.file.startswith("storage:"):
            pdf = await make_storage(get_settings()).get(args.file.removeprefix("storage:"))
        else:
            pdf = Path(args.file).read_bytes()
        info = DocumentInfo(
            doc_id=args.doc_id,
            title=args.title or args.doc_id.replace("_", " "),
            doc_type=args.doc_type,
            edition_year=args.edition_year,
            language=args.language,
            source_url=args.source_url,
            effective_from=args.effective_from,
            effective_to=args.effective_to,
        )
        llm = services.llm if services.settings.llm_provider == "gemini" else None
        if args.transcribe_pages and llm is None:
            raise ValueError("--transcribe-pages needs LLM_PROVIDER=gemini")
        parsed = await parse_document(pdf, info, llm, args.transcribe_pages)
        print(parsed.report)
        print(f"Title shown in citations: {info.title}")
        if args.report:
            args.report.parent.mkdir(parents=True, exist_ok=True)
            args.report.write_text(parsed.report, encoding="utf-8")
        scanned = parsed.scanned_pages
        if scanned:
            print(f"{len(scanned)} of {parsed.pages} pages are scans without text.")
        if args.dry_run:
            print("Dry run: nothing was indexed.")
            return 0
        if scanned and not args.skip_scanned_pages:
            raise ValueError(
                "scanned pages are not read, so nothing was indexed. Their numbers are in the "
                "report. --skip-scanned-pages indexes the rest of the document; "
                "--transcribe-pages has the model read the pages you name"
            )
        embedder = services.embedder
        if isinstance(embedder, GeminiEmbedder):
            embedder.progress = lambda done, total: print(f"Embedded {done}/{total}", flush=True)
        try:
            await index_document(pdf, info, parsed, services.ingest())
        except LLMError:
            if services.settings.embedding_cache_path:
                print("Stopped. The passages already embedded are kept: run the same command "
                      "again later to continue.")  # fmt: skip
            raise
        print(f"Indexed {len(parsed.chunks)} chunks of {info.doc_id} in {COLLECTION}.")
        return 0

    run_cli(run)


if __name__ == "__main__":
    main()
