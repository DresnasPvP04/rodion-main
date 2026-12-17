from app.agent.citations import SourceRegister, describe_markers, resolve_citations
from app.rag.index import Passage


def passage(chunk_id: str, article: str = "9001") -> Passage:
    return Passage(
        chunk_id,
        {
            "doc_id": "TEST_1999", "title": "Code de test", "edition_year": 1999,
            "article_number": article, "article_title": "Titre", "article_label": None,
            "paragraph_path": "I", "hierarchy": ["LIVRE"], "page_start": 2, "page_end": 3,
            "text": "Texte de test. " * 60,
        },
    )  # fmt: skip


def register(count: int = 2) -> SourceRegister:
    result = SourceRegister()
    for i in range(count):
        result.add(passage(f"chunk-{i}", f"900{i}"))
    return result


def test_same_passage_keeps_its_marker():
    sources = SourceRegister()
    assert sources.add(passage("a")) == "S1"
    assert sources.add(passage("b")) == "S2"
    assert sources.add(passage("a")) == "S1"
    assert len(sources) == 2


def test_valid_markers_become_citations_in_order_of_use():
    result = resolve_citations("Un [S2]. Deux [S1].", register())
    assert result.text == "Un [S2]. Deux [S1]."
    assert [c["marker"] for c in result.citations] == ["S2", "S1"]
    citation = result.citations[0]
    assert citation["location"] == "article 9001-I, p. 2-3"
    assert citation["edition_year"] == 1999
    assert citation["excerpt"].endswith("…")


def test_unknown_markers_are_removed_and_counted():
    result = resolve_citations("Vrai [S1]. Faux [S9]. Mixte [S1, S7].", register())
    assert result.text == "Vrai [S1]. Faux. Mixte [S1]."
    assert result.invalid_markers == ["S9", "S7"]
    assert [c["marker"] for c in result.citations] == ["S1"]


def test_duplicates_and_groups():
    result = resolve_citations("A [S1; S2][S1] B [S1]", register())
    assert result.text == "A [S1][S2][S1] B [S1]"
    assert [c["marker"] for c in result.citations] == ["S1", "S2"]


def test_other_brackets_are_left_alone():
    text = "[lien](https://exemple.test) [1] [SARL] S1"
    assert resolve_citations(text, register()).text == text


def test_history_replaces_markers_by_readable_references():
    cited = resolve_citations("Règle [S1].", register())
    assert describe_markers(cited.text, cited.citations) == (
        "Règle (Code de test 1999, article 9000-I, p. 2-3)."
    )
