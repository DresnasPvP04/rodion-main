"""PDF → cleaned lines with page numbers, footnotes and tables set apart.

The rules here were derived from the DGI's "CGI 2026" PDF (a Word export):
- body text is 11 pt; footnotes are about 8 pt, at the bottom of the page, and start with a number;
- footnote markers in the body are superscript digits, glued to the preceding word ("157-I¹²");
- justified lines are sometimes exported as one fragment per word, all on the same baseline;
- every page carries a running header and a printed page number;
- tables are drawn with ruling lines.
"""

import re
import unicodedata
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

import pymupdf

SUPERSCRIPT = 1
BOLD = 16
MIN_TEXT_CHARS = 25
_BULLETS = re.compile(r"[\uf0a7\uf0b7\uf0fc\uf0d8\uf076\u25aa\u25cf\u2023\uf02d]")
_TOC_LINE = re.compile(r"\.{6,}\s*\d*\s*$")
_FOOTNOTE_START = re.compile(r"^(\d{1,4})(?:\s|(?=[A-Z]))")


@dataclass
class Line:
    text: str
    page: int
    gap_before: bool = False
    """Vertical space before the line: it starts a new paragraph."""
    bold: bool = False
    kind: str = "text"  # text | table
    markers: list[int] = field(default_factory=list)
    """Footnote numbers referenced in this line."""


@dataclass
class ExtractedPage:
    number: int
    lines: list[Line] = field(default_factory=list)
    footnotes: dict[int, str] = field(default_factory=dict)
    tables: int = 0
    kind: str = "text"  # text | toc | empty | unreadable
    transcribed: bool = False


@dataclass
class _Row:
    """One visual line: every span sharing a baseline."""

    y0: float
    y1: float
    spans: list[dict[str, Any]]

    @property
    def text(self) -> str:
        return join_spans(self.spans)

    @property
    def size(self) -> float:
        sizes = [s["size"] for s in self.spans if s["text"].strip() and not _is_superscript(s)]
        return max(sizes, default=0)


def clean_text(text: str) -> str:
    text = unicodedata.normalize("NFC", text)
    text = text.replace("\u00ad", "").replace("\u2019", "'").replace("\u2018", "'")
    text = _BULLETS.sub("•", text)
    text = re.sub(r"\s*-{4,}\s*", " : ", text)  # leader dashes: "1 Euro ------ 11,218 DH"
    text = re.sub(r"[\x00-\x08\x0b-\x1f\x7f\ue000-\uf8ff]", "", text)
    return re.sub(r"[\s\u00a0\u202f]+", " ", text).strip()


def _is_superscript(span: dict[str, Any]) -> bool:
    return bool(span["flags"] & SUPERSCRIPT)


def join_spans(spans: Iterable[dict[str, Any]]) -> str:
    """Concatenate spans, restoring the space between fragments that are visibly apart."""
    text, right = "", None
    for span in spans:
        piece = span["text"]
        apart = right is not None and span["bbox"][0] - right > 1.0
        if apart and text and not text[-1].isspace() and not piece[:1].isspace():
            text += " "
        text += piece
        right = span["bbox"][2]
    return text


def extract_pages(pdf: bytes) -> list[ExtractedPage]:
    with pymupdf.open(stream=pdf, filetype="pdf") as doc:
        rows = [_page_rows(page) for page in doc]
        body_size = _body_size(rows)
        running = _running_lines(rows)
        return [
            _build_page(page, page_rows, body_size, running)
            for page, page_rows in zip(doc.pages(), rows, strict=True)
        ]


def render_page(pdf: bytes, number: int) -> bytes:
    """PNG of one page (1-based), for the transcription fallback."""
    with pymupdf.open(stream=pdf, filetype="pdf") as doc:
        return doc[number - 1].get_pixmap(dpi=200).tobytes("png")


def _page_rows(page: Any) -> list[_Row]:
    fragments = [
        line
        for block in page.get_text("dict")["blocks"]
        for line in block.get("lines", [])
        if any(s["text"].strip() for s in line["spans"])
    ]
    fragments.sort(key=lambda ln: (_baseline(ln), ln["bbox"][0]))
    rows: list[_Row] = []
    for line in fragments:
        spans = [s for s in line["spans"] if s["text"]]
        if rows and abs(_row_baseline(rows[-1]) - _baseline(line)) < 2.5:
            row = rows[-1]
            row.spans.extend(spans)
            row.y0, row.y1 = min(row.y0, line["bbox"][1]), max(row.y1, line["bbox"][3])
        else:
            rows.append(_Row(line["bbox"][1], line["bbox"][3], spans))
    for row in rows:
        row.spans.sort(key=lambda s: s["bbox"][0])
    return rows


def _baseline(line: dict[str, Any]) -> float:
    spans = [s for s in line["spans"] if s["text"].strip() and not _is_superscript(s)]
    return (spans or line["spans"])[0]["origin"][1]


def _row_baseline(row: _Row) -> float:
    return _baseline({"spans": row.spans})


def _body_size(pages: list[list[_Row]]) -> float:
    sizes: Counter[float] = Counter()
    for rows in pages:
        for row in rows:
            for span in row.spans:
                sizes[round(span["size"], 1)] += len(span["text"].strip())
    return sizes.most_common(1)[0][0] if sizes else 11.0


def _signature(row: _Row) -> tuple[str, int]:
    """Text with its numbers masked, and height on the page: a running line keeps both."""
    return re.sub(r"\d+", "#", clean_text(row.text)), round(row.y0 / 5)


def _running_lines(pages: list[list[_Row]]) -> set[tuple[str, int]]:
    """Headers, footers and page numbers: short lines repeated at the edges of many pages."""
    seen: Counter[tuple[str, int]] = Counter()
    for rows in pages:
        # "12 Article 6 de la loi de finances…" is at the bottom of most pages too, but it is a
        # footnote, not a footer.
        seen.update({_signature(r) for r in rows[:3]})
        seen.update({s for r in rows[-2:] if not re.match(r"# ?[^\W\d_]", (s := _signature(r))[0])})
    threshold = max(3, len(pages) * 0.3)
    return {
        s
        for s, count in seen.items()
        # A list item at the top of several pages ("12°- …") is body text.
        if count >= threshold and len(s[0]) < 120 and not re.match(r"#\s*[°)]|\w\s*[.)]-?\s", s[0])
    }


def _build_page(
    page: Any, rows: list[_Row], body_size: float, running: set[tuple[str, int]]
) -> ExtractedPage:
    result = ExtractedPage(number=page.number + 1)
    edges = {id(r) for r in rows[:3] + rows[-2:]}
    rows = [r for r in rows if not (id(r) in edges and _signature(r) in running)]
    if sum(len(r.text.strip()) for r in rows) < MIN_TEXT_CHARS:
        has_graphics = bool(page.get_images()) or len(page.get_drawings()) > 20
        result.kind = "unreadable" if has_graphics else "empty"
        if not rows:
            return result
    if sum(bool(_TOC_LINE.search(r.text.strip())) for r in rows) >= 5:
        # Not indexed, but the parse report compares the articles found with those listed here.
        result.kind = "toc"
        result.lines = [Line(clean_text(r.text), result.number) for r in rows]
        return result

    tables = _tables(page)
    in_table = [any(t[0] <= (r.y0 + r.y1) / 2 <= t[1] for t in tables) for r in rows]
    # Small print inside a table is not a footnote.
    below_tables = len(rows) - next((i for i, t in enumerate(reversed(in_table)) if t), len(rows))
    body, result.footnotes = _split_footnotes(rows[below_tables:], body_size)
    rows = rows[:below_tables] + body
    emitted: set[int] = set()
    previous: _Row | None = None
    for row in rows:
        middle = (row.y0 + row.y1) / 2
        inside = next((i for i, t in enumerate(tables) if t[0] <= middle <= t[1]), None)
        if inside is not None:
            if inside not in emitted:
                emitted.add(inside)
                markers = _markers(
                    (
                        r
                        for r in rows
                        if tables[inside][0] <= (r.y0 + r.y1) / 2 <= tables[inside][1]
                    ),
                    result.footnotes,
                )
                result.lines.append(
                    Line(tables[inside][2], result.number, True, kind="table", markers=markers)
                )
            previous = None
            continue
        line = _to_line(row, result.number, result.footnotes)
        if not line.text:
            continue
        line.gap_before = previous is None or row.y0 - previous.y1 > body_size * 0.35
        result.lines.append(line)
        previous = row
    result.tables = len(emitted)
    return result


def _to_line(row: _Row, page: int, footnotes: dict[int, str]) -> Line:
    kept = [
        # "1864," in superscript: the comma belongs to the sentence.
        s
        if (n := _marker(s, footnotes)) is None
        else {**s, "text": s["text"].replace(str(n), "", 1)}
        for s in row.spans
    ]
    visible = [s for s in kept if s["text"].strip()]
    return Line(
        text=clean_text(join_spans(kept)),
        page=page,
        bold=bool(visible) and all(s["flags"] & BOLD for s in visible if s["text"].strip(" .-–—:")),
        markers=_markers([row], footnotes),
    )


def _marker(span: dict[str, Any], footnotes: dict[int, str]) -> int | None:
    """Superscript digits are a footnote marker only if the page has that footnote: not in "m²"."""
    match = re.fullmatch(r"(\d+)[\s.,;:)]*", span["text"].strip())
    if not match or not _is_superscript(span) or int(match[1]) not in footnotes:
        return None
    return int(match[1])


def _markers(rows: Iterable[_Row], footnotes: dict[int, str]) -> list[int]:
    return [n for r in rows for s in r.spans if (n := _marker(s, footnotes)) is not None]


def _split_footnotes(rows: list[_Row], body_size: float) -> tuple[list[_Row], dict[int, str]]:
    """Footnotes are the trailing block of small text whose first line starts with a number."""
    start = len(rows)
    while start > 0 and 0 < rows[start - 1].size < body_size * 0.86:
        start -= 1
    while start < len(rows) and not _FOOTNOTE_START.match(rows[start].text.strip()):
        start += 1
    notes: dict[int, str] = {}
    current: int | None = None
    for row in rows[start:]:
        text = clean_text(row.text)
        match = _FOOTNOTE_START.match(text)
        first_span = next(s for s in row.spans if s["text"].strip())
        # A continuation line may begin with a number too ("76-21 pour l'année…"): a real
        # footnote number is printed smaller than its text.
        if match and (current is None or first_span["size"] < row.size - 0.5):
            current = int(match.group(1))
            notes[current] = text[match.end() :].strip()
        elif current is not None:
            notes[current] = f"{notes[current]} {text}".strip()
    return rows[:start], notes


def _is_vertical(item: tuple[Any, ...]) -> bool:
    """A vertical rule, drawn as a line, as a thin rectangle or as the side of a cell."""
    if item[0] == "l":
        return abs(item[1].x - item[2].x) < 1 and abs(item[1].y - item[2].y) > 8
    return item[0] == "re" and item[1].height > 8 and item[1].width < 300


def _tables(page: Any) -> list[tuple[float, float, str]]:
    """(top, bottom, rendered text) for every ruled table on the page."""
    # Looking for tables is slow; ruled tables always have several vertical lines.
    if sum(_is_vertical(item) for d in page.get_drawings() for item in d["items"]) < 3:
        return []
    found = []
    # "lines_strict" ignores the edges of shaded backgrounds, which otherwise cut rows in two.
    for table in page.find_tables(strategy="lines_strict").tables:
        cells = _fill_merged(table.extract())
        rendered = render_table(cells)
        first = " ".join(c for c in (cells[0] if cells else []) if c)
        # Some justified headings sit in a frame that looks like a table.
        if rendered and not re.match(r"(?i)article\s", first):
            found.append((table.bbox[1], table.bbox[3], rendered))
    return found


def _fill_merged(rows: list[list[str | None]]) -> list[list[str]]:
    """Cells covered by a merged one come back as None: repeat the value, so that every row can be
    read on its own."""
    filled: list[list[str]] = []
    for row in rows:
        cells: list[str] = []
        for i, cell in enumerate(row):
            if cell is not None:
                cells.append(clean_text(cell))
            elif i == 0:
                cells.append(filled[-1][0] if filled else "")
            else:
                cells.append(cells[-1])
        filled.append(cells)
    return filled


def render_table(cells: list[list[str]]) -> str:
    """Pipe-separated rows without the empty rows and columns that merged cells leave behind.
    A title merged across the whole width is written once. Empty if this is not really a table."""
    rows = [row for row in cells if any(row)]
    ordinary = [row for row in rows if len({c for c in row if c}) > 1]
    if len(ordinary) < 2:
        return ""
    width = max(map(len, rows))
    used = [i for i in range(width) if any(i < len(r) and r[i] for r in ordinary)]
    lines = []
    for row in rows:
        values = [row[i] if i < len(row) else "" for i in used]
        lines.append("| " + " | ".join(values[:1] if len(set(values)) == 1 else values) + " |")
    return "\n".join(lines)


def lines_from_transcription(text: str, page: int) -> list[Line]:
    """Lines of a page transcribed by the model: blank lines separate paragraphs."""
    lines: list[Line] = []
    gap = True
    for raw in text.splitlines():
        content = clean_text(raw)
        if not content:
            gap = True
            continue
        is_table = content.startswith("|") and content.endswith("|")
        if is_table and re.fullmatch(r"[|\s:-]+", content):
            continue
        if is_table and lines and lines[-1].kind == "table" and not gap:
            lines[-1].text += "\n" + content
        else:
            kind = "table" if is_table else "text"
            lines.append(Line(content, page, gap_before=gap, bold=True, kind=kind))
        gap = False
    return lines


class Dehyphenator:
    """Joins words cut at a line end.

    "ci-" + "dessus" must stay "ci-dessus" while "impo-" + "sition" must become "imposition".
    The document itself tells which: we look at how the word is written elsewhere in the text.
    """

    def __init__(self, texts: Iterable[str]) -> None:
        self.words: Counter[str] = Counter()
        for text in texts:
            self.words.update(re.findall(r"\w+(?:-\w+)+|\w+", text.lower()))

    def join(self, left: str, right: str) -> str:
        cut = re.search(r"(\w+)-$", left)
        tail = re.match(r"\w+", right)
        if not cut or not tail:
            return f"{left} {right}"
        head, rest = cut.group(1).lower(), tail.group(0).lower()
        if head.isalpha() and rest.isalpha():
            joined, hyphenated = self.words[head + rest], self.words[f"{head}-{rest}"]
            if joined > hyphenated:
                return left[:-1] + right
        return left + right
