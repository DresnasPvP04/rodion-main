"""Cleaned lines → hierarchy (livre, partie, titre, chapitre, section) and articles.

Annexes need care: in the CGI file they hold decrees that have their own "Article 7". Those are
indexed as annex passages without an `article_number`, so that looking up article 7 can only
return the article of the code.

Two layouts of article headings are read:
- bold, with the title on the heading line ("Article 5.- Territorialité"), as in the CGI;
- plain, when no article heading of the document is bold: "Article 5 : " opens a paragraph and
  the text of the article follows on the same line (seen in a copy of law 9-88). Such an article
  has no title.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass, field

from app.rag.ingest.extract import Dehyphenator, ExtractedPage, Line

SUFFIXES = "bis|ter|quater|quinquies|sexies|septies|octies|nonies|decies"
_LEVELS: list[tuple[str, re.Pattern[str]]] = [
    ("livre", re.compile(r"^LIVRE\s+(PREMIER|[IVX]+|\d+)\b", re.I)),
    (
        "partie",
        re.compile(r"^(PREMI[EÈ]RE|DEUXI[EÈ]ME|TROISI[EÈ]ME|QUATRI[EÈ]ME)\s+PARTIE\b", re.I),
    ),
    ("titre", re.compile(r"^TITRE\s+(PREMIER|[IVX]+|\d+)\b", re.I)),
    ("sous-titre", re.compile(r"^SOUS[\s-]+TITRE\s+(PREMIER|[IVX]+|\d+)\b", re.I)),
    ("chapitre", re.compile(r"^CHAPITRE\s+(PREMIER|[IVX]+|\d+)\b", re.I)),
    ("section", re.compile(r"^SECTION\s+([IVX]+|\d+|PREMI[EÈ]RE)\b", re.I)),
    ("sous-section", re.compile(r"^SOUS[\s-]+SECTION\s+([IVX]+|\d+)\b", re.I)),
    ("paragraphe", re.compile(r"^PARAGRAPHE\s+([IVX]+|\d+)\b", re.I)),
]
_ORDER = [name for name, _ in _LEVELS]
_ARTICLE = re.compile(
    rf"^(?:ARTICLE|ART\.?)\s+(premier|\d+(?:\s*er)?)(?:\s*({SUFFIXES})\b)?\s*"
    r"(?:[.:°\-–—]+\s*(.*)|)$",
    re.I | re.S,
)
_ANNEX_START = re.compile(r"^ANNEXES?\b", re.I)
_ANNEX_DOCUMENT = re.compile(
    r"^(D[EÉ]CRET|ARR[EÊ]T[EÉ]|D[EÉ]CISION|DISPOSITIONS FISCALES|TABLEAU|[EÉ]VOLUTION|COURS|LOI)\b"
)
_LIST_MARKER = re.compile(
    r"^(?:[IVX]{1,6}\s*(?:bis|ter)?\s*[.\-–]|[A-Z]\s*[.\-–]|\d{1,3}\s*°|[a-z]\s*[)\-–]|[•*\-–]\s)"
)


def normalize_article_number(text: str) -> str:
    """Canonical form: "Article 20 BIS" → "20 bis", "1er" and "premier" → "1", "92-I-6°" → "92"."""
    match = re.match(
        rf"\s*(?:articles?|art\.?)?\s*(premier|\d+)\s*(?:er\b)?\s*-?\s*({SUFFIXES})?\b", text, re.I
    )
    if not match:
        return re.sub(r"\s+", " ", text).strip().lower()
    number = "1" if match.group(1).lower() == "premier" else match.group(1)
    return f"{number} {match.group(2).lower()}" if match.group(2) else number


@dataclass
class Paragraph:
    text: str
    page_start: int
    page_end: int
    kind: str = "text"
    footnotes: list[str] = field(default_factory=list)


@dataclass
class Unit:
    """An article, or the text found between headings (preamble, annex passages)."""

    hierarchy: list[str]
    article_number: str | None
    article_label: str | None
    article_title: str | None
    page: int
    is_annex: bool = False
    paragraphs: list[Paragraph] = field(default_factory=list)


def _is_annex_document(text: str) -> bool:
    """ "DECRET N° 2-14-271 DU…" but not the bare "ARRETE :" that opens the enacting terms."""
    return bool(_ANNEX_DOCUMENT.match(text)) and text.isupper() and len(text) > 20


def is_heading(text: str) -> bool:
    return any(p.match(text) for _, p in _LEVELS) or bool(_ARTICLE.match(text))


def parse_structure(pages: Sequence[ExtractedPage]) -> list[Unit]:
    dehyphen = Dehyphenator(ln.text for p in pages for ln in p.lines)
    footnotes = {(p.number, n): t for p in pages for n, t in p.footnotes.items()}
    lines = [ln for p in pages if p.kind != "toc" for ln in p.lines]
    has_levels = any(ln.bold and p.match(ln.text) for ln in lines for _, p in _LEVELS)
    plain_articles = not any(
        ln.bold and ln.kind == "text" and _ARTICLE.match(ln.text) for ln in lines
    )
    levels: dict[str, str] = {}
    annex: list[str] = []
    in_annex = False
    units: list[Unit] = [Unit(["Préliminaires"], None, None, None, 1)]

    def hierarchy(article: bool) -> list[str]:
        if in_annex:
            return ["Annexes", *annex]
        # In a document without parts or chapters, an article is under no heading at all.
        unplaced = [] if article and not has_levels else ["Préliminaires"]
        return [levels[n] for n in _ORDER if n in levels] or unplaced

    def open_unit(page: int, number: str | None = None, label: str | None = None,
                  title: str | None = None) -> None:  # fmt: skip
        units.append(Unit(hierarchy(number is not None), number, label, title, page, in_annex))

    i = 0
    while i < len(lines):
        line = lines[i]
        if line.kind == "text" and line.bold:
            if not in_annex and _ANNEX_START.match(line.text) and len(units) > 1:
                in_annex, annex = True, []
                open_unit(line.page)
                i += 1
                continue
            level = next(((n, m) for n, p in _LEVELS if (m := p.match(line.text))), None)
            if level and not in_annex:
                title, i = _heading_text(lines, i, dehyphen, allow_gap=True)
                name = level[0]
                for lower in _ORDER[_ORDER.index(name) :]:
                    levels.pop(lower, None)
                levels[name] = title
                open_unit(line.page)
                continue
            if in_annex and _is_annex_document(line.text):
                title, i = _heading_text(lines, i, dehyphen, allow_gap=False)
                annex = [title[:200]]
                open_unit(line.page)
                continue
        # A plain heading opens a paragraph with a capital: "article 12." ending a sentence on
        # its own line is not one.
        plain = plain_articles and line.gap_before and line.text.startswith("A")
        if (
            line.kind == "text"
            and (line.bold or in_annex or plain)
            and (match := _ARTICLE.match(line.text))
        ):
            number = normalize_article_number(" ".join(g for g in match.groups()[:2] if g))
            outside = in_annex or (has_levels and not levels)
            if outside or not line.bold:
                # Outside the body: annexes, and the act that promulgates the code, printed before
                # its first heading. Those articles keep no number. Like plain headings, they
                # often carry their first sentence on the heading line.
                open_unit(line.page, None if outside else number, f"Article {number}")
                rest = (match.group(3) or "").strip()
                if rest:
                    lines[i] = Line(rest, line.page, True, False, "text", line.markers)
                else:
                    i += 1
            else:
                heading, i = _heading_text(lines, i, dehyphen, allow_gap=False)
                full = _ARTICLE.match(heading)
                title = (full.group(3) if full else match.group(3)) or ""
                open_unit(line.page, number, f"Article {number}", title.strip(" .-–—:") or None)
                notes = _notes([line], footnotes)
                if notes or "abrogé" in title:
                    text = f"{heading}" if "abrogé" in title else ""
                    units[-1].paragraphs.append(
                        Paragraph(text, line.page, line.page, "heading", notes)
                    )
            continue
        _append_line(units[-1], line, dehyphen, footnotes)
        i += 1
    return [u for u in units if any(p.text for p in u.paragraphs) or u.article_number]


def _heading_text(
    lines: Sequence[Line], start: int, dehyphen: Dehyphenator, *, allow_gap: bool
) -> tuple[str, int]:
    """A heading and its continuation lines. Titles of chapters sit below the heading, after a
    gap; article titles only continue on the directly following line."""
    text = lines[start].text
    i = start + 1
    while i < len(lines) and i - start <= 5:
        line = lines[i]
        if (
            not line.bold
            or line.kind != "text"
            or is_heading(line.text)
            or _LIST_MARKER.match(line.text)
            or (line.gap_before and not (allow_gap and i == start + 1))
            or _ANNEX_START.match(line.text)
        ):
            break
        separator = " — " if allow_gap and i == start + 1 and line.gap_before else None
        text = text + separator + line.text if separator else dehyphen.join(text, line.text)
        i += 1
    return text, i


def _notes(lines: Sequence[Line], footnotes: dict[tuple[int, int], str]) -> list[str]:
    return [
        f"{n}. {footnotes[(ln.page, n)]}"
        for ln in lines
        for n in ln.markers
        if (ln.page, n) in footnotes
    ]


def _same_columns(table: Paragraph, line: Line) -> bool:
    return _columns(table.text) == _columns(line.text)


def _columns(table: str) -> int:
    return max(row.count("|") for row in table.split("\n"))


def _append_line(
    unit: Unit, line: Line, dehyphen: Dehyphenator, footnotes: dict[tuple[int, int], str]
) -> None:
    notes = _notes([line], footnotes)
    last = unit.paragraphs[-1] if unit.paragraphs else None
    page_turn = last is not None and last.page_end != line.page
    if last and page_turn and last.kind == line.kind == "table" and _same_columns(last, line):
        last.text += "\n" + line.text
        last.page_end = line.page
        return
    # At the top of a page the vertical gap is unknown: an unfinished sentence continues.
    unfinished = last is not None and not re.search(r"[.;:!?»]\s*$", last.text)
    starts_new = (
        last is None
        or last.kind != "text"
        or line.kind != "text"
        or bool(_LIST_MARKER.match(line.text))
        or (not unfinished if page_turn else line.gap_before)
    )
    if starts_new:
        unit.paragraphs.append(Paragraph(line.text, line.page, line.page, line.kind, notes))
    else:
        assert last is not None
        last.text = dehyphen.join(last.text, line.text)
        last.page_end = line.page
        last.footnotes.extend(notes)
