"""Everything the application is made of, built once at start-up and injected where needed."""

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncEngine

from app.agent.registry import ToolRegistry
from app.core.config import Settings
from app.core.security import LoginThrottle
from app.db.session import SessionFactory, make_engine, make_session_factory
from app.fiscal.rules_loader import FiscalRules, load_rules
from app.llm import make_llm
from app.llm.base import LLMClient
from app.rag.embedder import Embedder, make_embedder
from app.rag.index import CorpusIndex, make_qdrant
from app.rag.ingest.pipeline import IngestServices
from app.rag.retriever import Retriever
from app.rag.sparse import SparseEncoder
from app.storage import Storage, make_storage
from app.tools import make_registry


@dataclass
class Services:
    settings: Settings
    engine: AsyncEngine
    session_factory: SessionFactory
    storage: Storage
    llm: LLMClient
    embedder: Embedder
    sparse: SparseEncoder
    index: CorpusIndex
    retriever: Retriever
    rules: FiscalRules
    registry: ToolRegistry
    throttle: LoginThrottle

    def ingest(self) -> IngestServices:
        return IngestServices(
            self.session_factory, self.storage, self.index, self.embedder, self.sparse
        )

    async def close(self) -> None:
        await self.index.client.close()
        await self.engine.dispose()


def build_services(settings: Settings, llm: LLMClient | None = None) -> Services:
    engine = make_engine(settings.database_url)
    embedder = make_embedder(settings)
    sparse = SparseEncoder()
    index = CorpusIndex(make_qdrant(settings), settings.qdrant_collection_alias)
    return Services(
        settings=settings,
        engine=engine,
        session_factory=make_session_factory(engine),
        storage=make_storage(settings),
        llm=llm or make_llm(settings),
        embedder=embedder,
        sparse=sparse,
        index=index,
        retriever=Retriever(index, embedder, sparse),
        rules=load_rules(settings.unverified_rules_allowed),
        registry=make_registry(),
        throttle=LoginThrottle(),
    )
