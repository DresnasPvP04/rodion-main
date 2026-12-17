"""Articles → chunks: one chunk per short article; long ones split at their own markers."""

import re
from collections.abc import Sequence
from dataclasses import dataclass, field

from app.rag.ingest.structure import Paragraph, Unit

MAX_TOKENS = 800
MIN_TOKENS = 120
_ROMAN = re.compile(r"^([IVX]{1,7})\s*(bis|ter|quater)?\s*\.?\s*[.\-–]")
_LETTER = re.compile(r"^([A-Z])\s*(bis|ter|quater)?\s*\.?\s*[.\-–]")
_NUMBER = re.compile(r"^(\d{1,3})\s*°\s*(bis|ter|quater)?")
_ITEM = re.compile(r"^([a-z])\s*[)\-–]")


def estimate_tokens(text: str) -> int:
    """About 3.6 characters per token for French legal text; only used to size chunks."""
    return round(len(text) / 3.6)


@dataclass
class Chunk:
    hierarchy: list[str]
    article_number: str | None
    article_label: str | None
    article_title: str | None
    paragraph_path: str | None
    page_start: int
    page_end: int
    text: str
    context: str | None = None
    """Lead-in sentences of the enclosing paragraphs, needed to read the passage correctly."""
    footnotes: list[str] = field(default_factory=list)
    is_annex: bool = False
    chunk_index: int = 0

    def breadcrumb(self, document: str) -> str:
        parts = [document, *self.hierarchy]
        if self.article_label:
            article = self.article_label
            if self.paragraph_path:
                article += f"-{self.paragraph_path}"
            parts.append(f"{article} — {self.article_title}" if self.article_title else article)
        return " > ".join(parts)

    def body(self) -> str:
        """The passage with its lead-in. Footnotes stay out of what is indexed."""
        return f"{self.context}\n{self.text}" if self.context else self.text


@dataclass
class _Piece:
    """A paragraph with its position in the article's outline."""

    paragraph: Paragraph
    path: tuple[str, ...]
    lead_ins: tuple[str, ...]


def chunk_units(units: Sequence[Unit]) -> list[Chunk]:
    chunks: list[Chunk] = []
    for unit in units:
        for pieces in _split(_outline(unit)):
            chunks.append(_make_chunk(unit, pieces))
    for index, chunk in enumerate(chunks):
        chunk.chunk_index = index
    return chunks


def _outline(unit: Unit) -> list[_Piece]:
    stack: list[tuple[int, str, str]] = []  # (level, label, lead-in text)
    intro = ""
    pieces: list[_Piece] = []
    for paragraph in unit.paragraphs:
        if not paragraph.text:
            continue
        marker = _marker(paragraph.text, stack) if paragraph.kind == "text" else None
        if marker:
            level, _label = marker
            while stack and stack[-1][0] >= level:
                stack.pop()
        lead_ins = tuple(filter(None, [intro, *(s[2] for s in stack)]))
        if marker:
            lead_in = paragraph.text if paragraph.text.rstrip().endswith(":") else ""
            stack.append((marker[0], marker[1], lead_in or _short_heading(paragraph.text)))
        elif not stack and paragraph.text.rstrip().endswith(":"):
            intro = paragraph.text
        for part in _split_paragraph(paragraph):
            pieces.append(_Piece(part, tuple(s[1] for s in stack), lead_ins))
    return pieces


def _short_heading(text: str) -> str:
    return text if len(text) < 120 else ""


def _marker(text: str, stack: Sequence[tuple[int, str, str]]) -> tuple[int, str] | None:
    """Outline level and label. Levels: I (1) > A (2) > 1° (3) > a (4)."""
    roman, letter = _ROMAN.match(text), _LETTER.match(text)
    if roman and letter:
        # "I." and "V." are roman numerals unless they continue a lettered list (…H, I).
        previous = next((s[1] for s in reversed(stack) if s[0] == 2), "")
        if previous[:1] and ord(previous[0]) + 1 == ord(letter.group(1)):
            roman = None
    for level, match in ((1, roman), (2, letter), (3, _NUMBER.match(text)), (4, _ITEM.match(text))):
        if match:
            label = match.group(1) + ("°" if level == 3 else "")
            if level < 4 and match.group(2):
                label += f" {match.group(2)}"
            return level, label
    return None


def _split_paragraph(paragraph: Paragraph) -> list[Paragraph]:
    """Only a paragraph that is too long on its own is cut, and then between sentences."""
    if estimate_tokens(paragraph.text) <= MAX_TOKENS:
        return [paragraph]
    if paragraph.kind == "table":
        pieces = paragraph.text.split("\n")
        # A title merged across the table comes before the row that names the columns.
        titled = len(pieces) > 1 and pieces[0].count("|") < pieces[1].count("|")
        separator, header = "\n", "\n".join(pieces[: 2 if titled else 1])
    else:
        pieces = re.split(r"(?<=[.;:])\s+(?=\S)", paragraph.text)
        separator, header = " ", ""
    parts: list[str] = []
    for piece in pieces:
        if parts and estimate_tokens(parts[-1] + piece) <= MAX_TOKENS:
            parts[-1] += separator + piece
        else:
            parts.append(f"{header}\n{piece}" if header and parts else piece)
    return [
        Paragraph(text, paragraph.page_start, paragraph.page_end, paragraph.kind,
                  paragraph.footnotes if i == 0 else [])
        for i, text in enumerate(parts)
    ]  # fmt: skip


def _size(pieces: Sequence[_Piece]) -> int:
    return sum(estimate_tokens(p.paragraph.text) + 1 for p in pieces)


def _split(pieces: list[_Piece], depth: int = 0) -> list[list[_Piece]]:
    """Split at the highest outline level that has several branches, then re-join small
    neighbours so that chunks stay close to, but under, the limit."""
    if not pieces:
        return []
    if _size(pieces) <= MAX_TOKENS:
        return [pieces]
    groups: list[list[_Piece]] = []
    for piece in pieces:
        if groups and groups[-1][0].path[: depth + 1] == piece.path[: depth + 1]:
            groups[-1].append(piece)
        else:
            groups.append([piece])
    if len(groups) == 1:
        deeper = any(len(p.path) > depth + 1 for p in pieces)
        groups = _split(pieces, depth + 1) if deeper else [[p] for p in pieces]
        if deeper:
            return groups
    parts = [
        part
        for group in groups
        for part in (_split(group, depth + 1) if len(group) > 1 else [group])
    ]
    merged: list[list[_Piece]] = []
    for part in parts:
        fits = merged and _size(merged[-1]) + _size(part) <= MAX_TOKENS
        small = merged and (_size(merged[-1]) < MIN_TOKENS or _size(part) < MIN_TOKENS)
        siblings = merged and merged[-1][0].path[:depth] == part[0].path[:depth]
        if fits and (siblings or small):
            merged[-1].extend(part)
        else:
            merged.append(part)
    return merged


def _common_path(pieces: Sequence[_Piece]) -> tuple[str, ...]:
    common = pieces[0].path
    for piece in pieces[1:]:
        n = 0
        while n < min(len(common), len(piece.path)) and common[n] == piece.path[n]:
            n += 1
        common = common[:n]
    return common


def _make_chunk(unit: Unit, pieces: Sequence[_Piece]) -> Chunk:
    paragraphs = [p.paragraph for p in pieces]
    text = "\n\n".join(p.text for p in paragraphs)
    lead_ins = [t for t in pieces[0].lead_ins if t not in text]
    heading_notes = [n for p in unit.paragraphs if p.kind == "heading" for n in p.footnotes]
    notes = list(dict.fromkeys(heading_notes + [n for p in paragraphs for n in p.footnotes]))
    return Chunk(
        hierarchy=unit.hierarchy,
        article_number=unit.article_number,
        article_label=unit.article_label,
        article_title=unit.article_title,
        paragraph_path="-".join(_common_path(pieces)) or None,
        page_start=min(p.page_start for p in paragraphs),
        page_end=max(p.page_end for p in paragraphs),
        text=text,
        context="\n".join(t if len(t) <= 400 else t[:400] + "…" for t in lead_ins) or None,
        footnotes=notes,
        is_annex=unit.is_annex,
    )
