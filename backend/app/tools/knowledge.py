"""`search_fiscal_law` and `get_article`: the only way to the knowledge base."""

from typing import Any, Literal

from pydantic import Field

from app.agent.context import ToolContext
from app.agent.registry import Tool, ToolArgs, ToolError, ToolResult
from app.db.repositories import CorpusRepo
from app.llm.base import LLMError
from app.rag.index import IndexUnavailable, Passage
from app.rag.retriever import DEFAULT_TOP_K, RetrievalError

MAX_ARTICLE_CHUNKS = 12
Year = Field(None, ge=1990, le=2100, description="Edition year of the text, e.g. the tax year. "
             "Omit for the latest loaded edition.")  # fmt: skip


class SearchArgs(ToolArgs):
    query: str = Field(
        min_length=1,
        max_length=500,
        description="What to look for, written in French with the terminology of the tax code, "
        "even when the user writes in another language.",
    )
    edition_year: int | None = Year
    doc_type: Literal["tax_code", "finance_law", "law", "circular", "decree"] | None = Field(
        None, description="Restrict to one type of document. Usually omitted."
    )
    top_k: int | None = Field(None, ge=1, le=10, description="Number of passages, 8 by default.")


class GetArticleArgs(ToolArgs):
    article_number: str = Field(
        min_length=1,
        max_length=40,
        description='Article number with its suffix if any: "92", "20 bis". Not the paragraph.',
    )
    edition_year: int | None = Year


def _present(passage: Passage, ctx: ToolContext) -> dict[str, Any]:
    p = passage.payload
    return {
        "ref": ctx.sources.add(passage),
        "document": p["title"],
        "edition_year": p["edition_year"],
        "location": passage.location,
        "article_number": p["article_number"],
        "article_title": p["article_title"],
        "part_of": " > ".join(p["hierarchy"]),
        "pages": f"{p['page_start']}-{p['page_end']}",
        **({"introduced_by": p["context"]} if p["context"] else {}),
        "text": p["text"],
    }


def _unavailable() -> ToolError:
    # Said plainly, so that the model reports an outage and not an absence of texts.
    return ToolError(
        "search_unavailable",
        "La base documentaire est momentanément indisponible. Aucun texte n'a pu être consulté.",
    )


async def search_fiscal_law(args: SearchArgs, ctx: ToolContext) -> ToolResult:
    documents = await CorpusRepo(ctx.db).all()
    try:
        edition, passages = await ctx.retriever.search(
            args.query, documents, args.edition_year, args.doc_type, args.top_k or DEFAULT_TOP_K
        )
    except RetrievalError as exc:
        raise ToolError(exc.code, exc.message, **exc.details) from exc
    except (IndexUnavailable, LLMError) as exc:
        raise _unavailable() from exc
    return {
        "edition_used": edition,
        "editions_available": sorted({d.edition_year for d in documents}, reverse=True),
        "results": [_present(p, ctx) for p in passages],
    }


async def get_article(args: GetArticleArgs, ctx: ToolContext) -> ToolResult:
    documents = await CorpusRepo(ctx.db).all()
    try:
        found = await ctx.retriever.get_article(args.article_number, documents, args.edition_year)
    except RetrievalError as exc:
        raise ToolError(exc.code, exc.message, **exc.details) from exc
    except IndexUnavailable as exc:
        raise _unavailable() from exc
    if not found.passages:
        raise ToolError(
            "not_found",
            f"L'article {args.article_number} n'existe pas dans l'édition {found.edition}.",
            closest_articles=found.closest,
        )
    shown = found.passages[:MAX_ARTICLE_CHUNKS]
    result: ToolResult = {
        "edition_used": found.edition,
        "results": [_present(p, ctx) for p in shown],
    }
    if len(shown) < len(found.passages):
        result["note"] = (
            f"Article très long : {len(shown)} passages sur {len(found.passages)} sont donnés. "
            "Pour la suite, utiliser search_fiscal_law avec des termes précis."
        )
    return result


SEARCH = Tool(
    name="search_fiscal_law",
    label="Recherche dans les textes fiscaux…",
    description=(
        "Search the official Moroccan tax texts (Code Général des Impôts and other loaded "
        "documents) and return the most relevant passages with reference markers to cite. Use it "
        "for any question about what the law says: rates, exemptions, deadlines, obligations, "
        "definitions, penalties. Do not use it when the user names an article number: use "
        "get_article. Do not use it for arithmetic."
    ),
    args_model=SearchArgs,
    run=search_fiscal_law,
)
GET_ARTICLE = Tool(
    name="get_article",
    label="Lecture de l'article…",
    description=(
        "Return the full text of one article of the tax code by its number, with reference markers "
        "to cite. Use it when the user names an article, or when a passage refers to another "
        "article that you need. Returns the closest existing numbers if the article does not exist."
    ),
    args_model=GetArticleArgs,
    run=get_article,
)
