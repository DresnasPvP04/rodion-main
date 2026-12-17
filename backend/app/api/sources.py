import uuid
from typing import Any

from fastapi import APIRouter

from app.api.deps import ServicesDep, UserDep
from app.core.errors import AppError, not_found
from app.rag.index import IndexUnavailable

router = APIRouter(prefix="/sources", tags=["sources"])


@router.get("/{chunk_id}")
async def read_source(chunk_id: uuid.UUID, _: UserDep, services: ServicesDep) -> dict[str, Any]:
    try:
        passage = await services.index.get(str(chunk_id))
    except IndexUnavailable:
        raise AppError(
            503, "search_unavailable", "La base documentaire est momentanément indisponible."
        ) from None
    if passage is None:
        raise not_found("Passage")
    return {"chunk_id": passage.chunk_id, "location": passage.location, **passage.payload}
