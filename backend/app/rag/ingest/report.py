"""The parse report: how a person judges whether parsing worked."""

import itertools
import re
from collections import Counter
from collections.abc import Sequence

from app.rag.ingest.chunk import Chunk, estimate_tokens
from app.rag.ingest.extract import ExtractedPage
from app.rag.ingest.structure import SUFFIXES, Unit, normalize_article_number

_TOC_ARTICLE = re.compile(rf"^ARTICLE\s+(premier|\d+(?:\s*er)?)\s*({SUFFIXES})?\b", re.I)


def toc_articles(pages: Sequence[ExtractedPage]) -> list[str]:
    """Articles listed in the document's own table of contents: an independent check."""
    return [
        normalize_article_number(" ".join(filter(None, match.groups())))
        for page in pages
        if page.kind == "toc"
        for line in page.lines
        if (match := _TOC_ARTICLE.match(line.text))
    ]


def sequence_gaps(numbers: Sequence[str]) -> list[str]:
    present = sorted({int(m.group()) for n in numbers if (m := re.match(r"\d+", n))})
    gaps = []
    for before, after in itertools.pairwise(present):
        if after - before > 1:
            gaps.append(f"{before + 1}" if after - before == 2 else f"{before + 1}-{after - 1}")
    return gaps


def _ranges(numbers: Sequence[int]) -> str:
    out: list[list[int]] = []
    for n in numbers:
        if out and n == out[-1][1] + 1:
            out[-1][1] = n
        else:
            out.append([n, n])
    return ", ".join(f"{a}-{b}" if b > a else str(a) for a, b in out) or "none"


def _listing(items: Sequence[str]) -> str:
    return ", ".join(items) or "none"


def build_report(
    title: str, pages: Sequence[ExtractedPage], units: Sequence[Unit], chunks: Sequence[Chunk]
) -> str:
    articles = [(u.article_number, u) for u in units if u.article_number]
    numbers = [n for n, _ in articles]
    duplicates = [n for n, count in Counter(numbers).items() if count > 1]
    empty = [n for n, u in articles if not any(p.text for p in u.paragraphs)]
    repealed = [
        n
        for n, u in articles
        if u.article_title and "abrogé" in u.article_title and len(u.paragraphs) <= 1
    ]
    kinds = {k: [p.number for p in pages if p.kind == k] for k in ("toc", "empty", "unreadable")}
    toc = toc_articles(pages)
    span = f" (first {numbers[0]}, last {numbers[-1]})" if numbers else ""
    annex_chunks = sum(c.is_annex for c in chunks)
    lines = [
        f"# Parse report: {title}",
        "",
        f"- Pages: {len(pages)}",
        f"- Articles: {len(articles)}{span}",
        f"- Gaps in the sequence: {_listing(sequence_gaps(numbers))}",
        f"- Duplicates: {_listing(duplicates)}",
        f"- Empty articles: {_listing(empty)}",
        f"- Repealed, kept as a one-line entry: {_listing(repealed)}",
        f"- Chunks: {len(chunks)}, of which {annex_chunks} in annexes "
        "(annex passages carry no article number, on purpose)",
        f"- Pages with tables: {_ranges([p.number for p in pages if p.tables])}",
        f"- Pages transcribed by the model: {_ranges([p.number for p in pages if p.transcribed])}",
        f"- Pages skipped as table of contents: {_ranges(kinds['toc'])}",
        f"- Empty pages: {_ranges(kinds['empty'])}",
        f"- Scanned pages (images without text), missing from the index: "
        f"{_ranges(kinds['unreadable'])}",
    ]
    if toc:
        lines.append(
            f"- The document's table of contents lists {len(toc)} articles. "
            f"Listed but not parsed: {_listing([n for n in toc if n not in numbers])}. "
            f"Parsed but not listed: {_listing([n for n in numbers if n not in toc])}."
        )
    lines += ["", "## Ten longest chunks", "", "| Tokens (est.) | Where | Pages |", "|---|---|---|"]
    for chunk in sorted(chunks, key=lambda c: -len(c.text))[:10]:
        where = chunk.article_label or chunk.hierarchy[-1][:60]
        path = f"-{chunk.paragraph_path}" if chunk.paragraph_path else ""
        lines.append(
            f"| {estimate_tokens(chunk.text)} | {where}{path} "
            f"| {chunk.page_start}-{chunk.page_end} |"
        )
    lines += ["", "## Article sequence", "", _listing(numbers), ""]
    return "\n".join(lines)
