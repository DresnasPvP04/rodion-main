import pymupdf
import pytest

from app.fixtures import TEST_CORPUS
from app.llm.base import LLMError
from app.rag.embedder import BATCH_SIZE, EmbeddingCache, GeminiEmbedder
from app.rag.ingest.chunk import MAX_TOKENS, _split_paragraph, chunk_units, estimate_tokens
from app.rag.ingest.extract import (
    Dehyphenator,
    ExtractedPage,
    Line,
    extract_pages,
    lines_from_transcription,
    render_table,
)
from app.rag.ingest.pipeline import Transcription, parse_document
from app.rag.ingest.report import sequence_gaps
from app.rag.ingest.structure import Paragraph, normalize_article_number, parse_structure


@pytest.fixture(scope="module")
def pages(test_pdf):
    return extract_pages(test_pdf)


@pytest.fixture(scope="module")
def chunks(pages):
    return chunk_units(parse_structure(pages))


def by_article(chunks, number):
    return [c for c in chunks if c.article_number == number]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("92", "92"),
        ("Article 20 BIS", "20 bis"),
        ("art. 20bis", "20 bis"),
        ("premier", "1"),
        ("1er", "1"),
        ("92-I-6°", "92"),
        ("125  quinquies", "125 quinquies"),
        ("  247 ter ", "247 ter"),
    ],
)
def test_article_number_normalisation(text, expected):
    assert normalize_article_number(text) == expected


def test_header_and_page_numbers_are_removed(pages):
    lines = [ln.text for p in pages[1:8] for ln in p.lines]
    assert "CODE DE TEST" not in lines
    assert not any(text.isdigit() for text in lines)


def test_footnotes_are_attached_to_their_article_and_kept_out_of_the_text(chunks):
    [chunk] = by_article(chunks, "9001")
    assert chunk.footnotes == ["1. Modifié par la loi fictive n° 00-01"]
    assert "loi fictive" not in chunk.text
    assert chunk.article_title == "Champ d'application"  # without the marker


def test_hyphenation_at_line_ends(chunks):
    [chunk] = by_article(chunks, "9001")
    assert "l'enclos visé ci-dessus est soumis à une déclaration annuelle" in chunk.text


def test_sentence_continues_across_pages(chunks):
    [chunk] = by_article(chunks, "9001")
    assert "lorsque la mesure comporte une fraction" in chunk.text
    assert (chunk.page_start, chunk.page_end) == (2, 3)


def test_hierarchy_and_suffixed_numbers(chunks):
    [chunk] = by_article(chunks, "9001 bis")
    assert chunk.hierarchy == [
        "LIVRE PREMIER — REGLES FICTIVES",
        "TITRE PREMIER — LA TAXE SUR LES LICORNES",
    ]
    assert "9001 bis — Exonération des licornes naines" in chunk.breadcrumb("TEST 1999")
    assert "TITRE II" in by_article(chunks, "9003")[0].breadcrumb("TEST 1999")


def test_first_article_and_repealed_article(chunks):
    assert by_article(chunks, "1")[0].article_title == "Définition des licornes"
    assert "abrogé" in by_article(chunks, "9002")[0].text


def test_table_is_legible(chunks):
    assert "| Grand dragon | 77 écus |" in by_article(chunks, "9003")[0].text


def test_no_row_of_a_table_is_lost():
    title, alone = ["TITRE", "TITRE", "TITRE"], ["Note de test", "", ""]
    cells = [title, ["Cat", "A", ""], ["x", "1", ""], ["", "", ""], alone]
    assert render_table(cells).splitlines() == [
        "| TITRE |",
        "| Cat | A |",
        "| x | 1 |",
        "| Note de test |  |",
    ]
    assert render_table([title, alone]) == ""


def test_long_table_repeats_its_title_and_header():
    rows = "\n".join(f"| ligne {i} | valeur de test numéro {i} |" for i in range(300))
    parts = _split_paragraph(Paragraph(f"| TITRE |\n| Col A | Col B |\n{rows}", 1, 1, "table"))
    assert len(parts) > 1
    assert all(p.text.startswith("| TITRE |\n| Col A | Col B |\n| ligne") for p in parts)


def test_long_article_splits_at_its_own_markers(chunks):
    parts = by_article(chunks, "9004")
    assert len(parts) > 1
    assert all(estimate_tokens(c.text) <= MAX_TOKENS for c in parts)
    text = "\n\n".join(c.text for c in parts)
    positions = [text.index(f"{n}°- texte de test numéro {n} :") for n in range(1, 25)]
    assert positions == sorted(positions)
    for part in parts:
        assert part.text.endswith((";", ".", ":"))
    group_b = next(c for c in parts if c.text.startswith("B.-"))
    assert group_b.paragraph_path == "B"
    assert "obligations suivantes" in (group_b.context or "")


def test_annex_articles_do_not_take_a_code_article_number(chunks):
    [annex] = [c for c in chunks if c.is_annex]
    assert annex.article_number is None
    assert annex.article_label == "Article 9001"
    assert "registre vert" in annex.text
    assert len(by_article(chunks, "9001")) == 1


def test_table_of_contents_is_skipped_but_checked(pages, parsed):
    assert [p.number for p in pages if p.kind == "toc"] == [pages[-1].number]
    assert "lists 6 articles. Listed but not parsed: none. Parsed but not listed: none" in (
        parsed.report
    )


def test_report_shows_gaps():
    assert sequence_gaps(["1", "2", "2 bis", "4", "9"]) == ["3", "5-8"]
    assert sequence_gaps(["1", "2"]) == []


def test_dehyphenator_follows_the_document():
    join = Dehyphenator(["ci-dessus", "imposition", "ci-dessus dessus"]).join
    assert join("l'article ci-", "dessus") == "l'article ci-dessus"
    assert join("l'impo-", "sition est") == "l'imposition est"
    assert join("mot-", "inconnu") == "mot-inconnu"
    assert join("fin de", "ligne") == "fin de ligne"


def test_transcribed_page_is_parsed_like_the_others():
    text = "Article 9100.- Titre fictif\n\nTexte de test.\n\n| a | b |\n|---|---|\n| c | d |"
    lines = lines_from_transcription(text, 5)
    units = parse_structure([ExtractedPage(5, lines)])
    unit = next(u for u in units if u.article_number == "9100")
    assert [p.text for p in unit.paragraphs] == ["Texte de test.", "| a | b |\n| c | d |"]


def test_lettered_list_continues_with_i():
    """An "I." after "H." is a letter, not the roman numeral one."""
    texts = ["I.- premier", "G.- sept", "H.- huit", "I.- neuf", "II.- second"]
    lines = [Line("Article 9200.- Liste", 1, True, True)]
    lines += [Line(t + " " + "mot " * 400 + ";", 1, True) for t in texts]
    chunks = chunk_units(parse_structure([ExtractedPage(1, lines)]))
    assert [c.paragraph_path for c in chunks] == ["I", "I-G", "I-H", "I-I", "II"]


def test_overlong_paragraph_is_cut_between_sentences():
    body = " ".join(f"Phrase fictive numéro {i} sur les licornes." for i in range(300))
    lines = [Line("Article 9300.- Long", 1, True, True), Line(body, 1, True)]
    chunks = chunk_units(parse_structure([ExtractedPage(1, lines)]))
    assert len(chunks) > 1
    assert all(c.text.startswith("Phrase") and c.text.endswith(".") for c in chunks)
    assert " ".join(c.text for c in chunks) == body


def scanned_pdf() -> bytes:
    """One page of text, then one page that is only a picture."""
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 100), "Premier texte de test, sans valeur juridique.")
    pixmap = pymupdf.Pixmap(pymupdf.csGRAY, pymupdf.IRect(0, 0, 40, 40))
    pixmap.clear_with(200)
    page = doc.new_page()
    page.insert_image(page.rect, pixmap=pixmap)
    return doc.tobytes()


class NoModel:
    """Stands where the model would be: any use of it fails the test."""

    def __getattr__(self, name):
        raise AssertionError(f"the model was used ({name})")


async def test_a_scanned_page_is_reported_and_never_sent_to_the_model():
    parsed = await parse_document(scanned_pdf(), TEST_CORPUS, NoModel())
    assert parsed.pages == 2
    assert parsed.scanned_pages == (2,)
    assert "Scanned pages (images without text), missing from the index: 2" in parsed.report
    assert ["Premier texte de test" in c.text for c in parsed.chunks] == [True]


async def test_transcribing_a_page_is_an_explicit_request():
    class Model:
        asked = 0

        async def read_document(self, **kwargs):
            self.asked += 1
            return Transcription(text="Second texte de test, transcrit.")

    model = Model()
    parsed = await parse_document(scanned_pdf(), TEST_CORPUS, model, {2})
    assert model.asked == 1
    assert parsed.scanned_pages == ()
    text = " ".join(c.text for c in parsed.chunks)
    assert "Premier texte de test" in text and "Second texte de test" in text
    with pytest.raises(ValueError, match="LLM_PROVIDER=gemini"):
        await parse_document(scanned_pdf(), TEST_CORPUS, None, {2})


class CountingEmbedder(GeminiEmbedder):
    """The real batching and cache, with the API call replaced."""

    def __init__(self, cache, fail_after=None):
        super().__init__("k", "m", 3, cache)
        self.sent: list[list[str]] = []
        self.fail_after = fail_after

    async def _embed(self, prompts):
        if self.fail_after is not None and len(self.sent) >= self.fail_after:
            raise LLMError("llm_rate_limited")
        self.sent.append(prompts)
        return [[len(p) / 7, 0.1, -1e-9] for p in prompts]


async def test_an_interrupted_embedding_run_resumes_where_it_stopped(tmp_path):
    cache = EmbeddingCache(str(tmp_path / "cache" / "vectors.sqlite"))
    titles = [f"Titre {i}" for i in range(BATCH_SIZE * 2 + 10)]
    texts = [f"Texte de test {i}" for i in range(len(titles))]

    interrupted = CountingEmbedder(cache, fail_after=1)
    with pytest.raises(LLMError):
        await interrupted.embed_documents(titles, texts)
    assert [len(b) for b in interrupted.sent] == [BATCH_SIZE]

    resumed = CountingEmbedder(cache)
    progress: list[tuple[int, int]] = []
    resumed.progress = lambda done, total: progress.append((done, total))
    vectors = await resumed.embed_documents(titles, texts)
    assert [len(b) for b in resumed.sent] == [BATCH_SIZE, 10]
    assert progress == [(BATCH_SIZE * 2, len(titles)), (len(titles), len(titles))]

    again = CountingEmbedder(EmbeddingCache(str(cache.path)))
    assert await again.embed_documents(titles, texts) == vectors
    assert again.sent == []
    assert vectors == await CountingEmbedder(None).embed_documents(titles, texts)

    texts[3] = "Texte de test modifié"
    await again.embed_documents(titles, texts)
    assert again.sent == [["title: Titre 3 | text: Texte de test modifié"]]


async def test_the_cache_is_per_model_and_size(tmp_path):
    cache = EmbeddingCache(str(tmp_path / "vectors.sqlite"))
    first = CountingEmbedder(cache)
    await first.embed_documents(["a", "a"], ["même texte", "même texte"])
    assert [len(b) for b in first.sent] == [1]
    other = CountingEmbedder(cache)
    other.model = "autre"
    await other.embed_documents(["a"], ["même texte"])
    assert len(other.sent) == 1


def test_plain_article_headings_carry_their_text_on_the_same_line():
    """A law whose headings are not bold: "Article 9301 : " then the text, with no title."""

    def line(text, gap=False, bold=False):
        return Line(text, 1, gap, bold)

    page = ExtractedPage(
        1,
        [
            line("Loi fictive n° 0-00 de test", gap=True, bold=True),
            line("Texte de promulgation fictif.", gap=True),
            line("Article Premier :(modifié par la loi n° 0-01). Premier texte de", gap=True),
            line("test, conformément au dit"),
            line("article 9302."),
            line("Second alinéa de test.", gap=True),
            line("Article 9302 : Deuxième texte de test.", gap=True),
            line("Article 9303", gap=True),
            line("Troisième texte de test.", gap=True),
        ],
    )
    units = parse_structure([page])
    assert [(u.article_number, u.article_title, u.hierarchy) for u in units] == [
        (None, None, ["Préliminaires"]),
        ("1", None, []),
        ("9302", None, []),
        ("9303", None, []),
    ]
    assert [p.text for p in units[1].paragraphs] == [
        "(modifié par la loi n° 0-01). Premier texte de test, conformément au dit article 9302.",
        "Second alinéa de test.",
    ]
    assert [p.text for p in units[2].paragraphs] == ["Deuxième texte de test."]
    assert [p.text for p in units[3].paragraphs] == ["Troisième texte de test."]
    chunks = chunk_units(units)
    assert chunks[1].breadcrumb("LOI FICTIVE") == "LOI FICTIVE > Article 1"


def test_plain_headings_are_ignored_where_articles_are_bold(chunks):
    """In the code, "Article 9002 : …" opening an ordinary paragraph stays in its article."""
    page = ExtractedPage(
        1,
        [
            Line("Article 9401.- Titre fictif", 1, True, True),
            Line("Texte de test.", 1, True),
            Line("Article 9402 : cité dans un alinéa de test.", 1, True),
        ],
    )
    units = parse_structure([page])
    assert [u.article_number for u in units] == ["9401"]
    assert units[0].hierarchy == []
