import uuid

from fastapi import APIRouter

from app.api.deps import DbDep, UserDep
from app.api.schemas import FeedbackIn
from app.core.errors import not_found
from app.db.repositories import MessageRepo

router = APIRouter(prefix="/messages", tags=["feedback"])


@router.post("/{message_id}/feedback", status_code=204)
async def give_feedback(message_id: uuid.UUID, body: FeedbackIn, user: UserDep, db: DbDep) -> None:
    repo = MessageRepo(db, user.id)
    message = await repo.get(message_id)
    if message is None or message.role != "assistant":
        raise not_found("Message")
    await repo.set_feedback(message_id, body.rating, body.comment or None)
    await db.commit()
