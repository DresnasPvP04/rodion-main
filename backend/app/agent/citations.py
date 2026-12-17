"""Reference markers: the register that issues them and the clean-up of the final text (§7.6)."""

import re
from dataclasses import dataclass, field
from typing import Any

from app.rag.index import Passage

_GROUP = re.compile(r"[ \t]*\[\s*(S\d+(?:\s*[,;]\s*S?\d+)*)\s*\]")
EXCERPT_LENGTH = 320


class SourceRegister:
    """Markers S1, S2… for the passages retrieved during one turn."""

    def __init__(self) -> None:
        self._markers: dict[str, str] = {}
        self._passages: dict[str, Passage] = {}

    def add(self, passage: Passage) -> str:
        """The marker of a passage; the same passage keeps its marker."""
        if passage.chunk_id not in self._markers:
            marker = f"S{len(self._markers) + 1}"
            self._markers[passage.chunk_id] = marker
            self._passages[marker] = passage
        return self._markers[passage.chunk_id]

    def get(self, marker: str) -> Passage | None:
        return self._passages.get(marker)

    def __len__(self) -> int:
        return len(self._passages)

    def sources(self) -> list[dict[str, Any]]:
        return [source_object(m, p) for m, p in self._passages.items()]


def source_object(marker: str, passage: Passage) -> dict[str, Any]:
    """The shape stored in `messages.citations` and sent in the `sources` event."""
    p = passage.payload
    text = " ".join(p["text"].split())
    return {
        "marker": marker,
        "chunk_id": passage.chunk_id,
        "doc_id": p["doc_id"],
        "title": p["title"],
        "edition_year": p["edition_year"],
        "article_number": p["article_number"],
        "article_title": p["article_title"],
        "location": passage.location,
        "page_start": p["page_start"],
        "page_end": p["page_end"],
        "excerpt": text[:EXCERPT_LENGTH] + ("…" if len(text) > EXCERPT_LENGTH else ""),
    }


@dataclass
class CitedText:
    text: str
    citations: list[dict[str, Any]] = field(default_factory=list)
    invalid_markers: list[str] = field(default_factory=list)


def resolve_citations(text: str, register: SourceRegister) -> CitedText:
    """Split grouped markers, drop those that do not resolve, list the sources really cited."""
    cited: dict[str, dict[str, Any]] = {}
    invalid: list[str] = []

    def replace(match: re.Match[str]) -> str:
        kept = []
        for number in re.findall(r"\d+", match.group(1)):
            marker = f"S{int(number)}"
            passage = register.get(marker)
            if passage is None:
                invalid.append(marker)
            elif marker not in kept:
                kept.append(marker)
                cited.setdefault(marker, source_object(marker, passage))
        space = " " if match.group(0)[0] in " \t" and kept else ""
        return space + "".join(f"[{m}]" for m in kept)

    cleaned = _GROUP.sub(replace, text)
    return CitedText(cleaned, list(cited.values()), invalid)


def describe_markers(text: str, citations: list[dict[str, Any]]) -> str:
    """For history: markers are only valid within their own turn, so an earlier answer is replayed
    with readable references instead of [S1], which could now designate another passage."""
    by_marker = {c["marker"]: c for c in citations}

    def replace(match: re.Match[str]) -> str:
        names = [
            f"{c['title']} {c['edition_year']}, {c['location']}"
            for n in re.findall(r"\d+", match.group(1))
            if (c := by_marker.get(f"S{n}"))
        ]
        return f" ({' ; '.join(names)})" if names else ""

    return _GROUP.sub(replace, text)
