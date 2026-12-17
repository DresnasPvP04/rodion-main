"""BM25 sparse vectors (FastEmbed), configured for French legal text.

Two adjustments to the stock French configuration:
- stems lose their accents, so that "societes" matches "sociétés";
- the stop words are listed here, which spares a download at start-up.
"""

import unicodedata
from collections.abc import Sequence
from pathlib import Path

from fastembed.sparse.bm25 import Bm25
from py_rust_stemmers import SnowballStemmer  # pyright: ignore[reportAttributeAccessIssue]
from qdrant_client import models

_STOPWORDS = set(
    """a à afin ai ainsi au aucun aucune auquel aussi autre autres aux auxquelles auxquels avec
    avoir c ce ceci cela celle celles celui cependant ces cet cette ceux chaque ci comme d dans de
    depuis des desdites desdits desquelles desquels dont du dudit duquel elle elles en entre est et
    étant été être eu eux fait font il ils j je l la ladite laquelle le ledit lequel les lesdites
    lesdits lesquelles lesquels leur leurs lors lorsque lui m ma mais me même mes moi mon n ne ni
    non nos notre nous on ont ou où par pas pour qu quand que quel quelle quelles quels qui quoi s
    sa sans se selon sera seront ses si soit son sont sous sur t ta te tel telle telles tels toi ton
    tous tout toute toutes tu un une vers vos votre vous y""".split()
)


def _fold(text: str) -> str:
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode() or text


class _FoldingStemmer:
    def __init__(self) -> None:
        self._stemmer = SnowballStemmer("french")

    def stem_word(self, word: str) -> str:
        return _fold(self._stemmer.stem_word(word))


class SparseEncoder:
    def __init__(self) -> None:
        self._model = Bm25(
            "Qdrant/bm25",
            stemmer=_FoldingStemmer(),
            stopwords=_STOPWORDS | {_fold(w) for w in _STOPWORDS},
            avg_len=180,
            # Nothing is loaded from here: stemmer and stop words are given above. Naming a
            # local directory is what keeps FastEmbed from contacting Hugging Face.
            specific_model_path=str(Path(__file__).parent),
        )

    def documents(self, texts: Sequence[str]) -> list[models.SparseVector]:
        return [
            models.SparseVector(indices=e.indices.tolist(), values=e.values.tolist())
            for e in self._model.embed(list(texts))
        ]

    def query(self, text: str) -> models.SparseVector:
        e = next(iter(self._model.query_embed(text)))
        return models.SparseVector(
            indices=e.indices.tolist(), values=[float(v) for v in e.values.tolist()]
        )
