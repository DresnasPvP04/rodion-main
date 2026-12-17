import uuid

from fastapi import APIRouter
from fastapi.responses import StreamingResponse

from app.agent.turn import hydrate_attachments
from app.api.deps import DbDep, ServicesDep, TurnsDep, UserDep
from app.api.schemas import (
    ConversationCreate,
    ConversationDetail,
    ConversationOut,
    ConversationRename,
    MessageIn,
    MessageOut,
)
from app.core.errors import not_found
from app.db.repositories import ConversationRepo, ExtractionRepo, FileRepo, MessageRepo

router = APIRouter(prefix="/conversations", tags=["conversations"])


@router.get("")
async def list_conversations(user: UserDep, db: DbDep) -> list[ConversationOut]:
    return [ConversationOut.model_validate(c) for c in await ConversationRepo(db, user.id).all()]


@router.post("", status_code=201)
async def create_conversation(
    body: ConversationCreate, user: UserDep, db: DbDep
) -> ConversationOut:
    conversation = await ConversationRepo(db, user.id).create(body.title)
    await db.commit()
    return ConversationOut.model_validate(conversation)


@router.get("/{conversation_id}")
async def read_conversation(
    conversation_id: uuid.UUID, user: UserDep, db: DbDep
) -> ConversationDetail:
    conversation = await ConversationRepo(db, user.id).get(conversation_id)
    if conversation is None:
        raise not_found("Conversation")
    repo = MessageRepo(db, user.id)
    messages = await repo.all(conversation_id)
    ids = [m.id for m in messages if m.role == "assistant"]
    tools = await repo.tools_used(ids)
    feedback = await repo.feedback(ids)
    extractions = ExtractionRepo(db, user.id)
    return ConversationDetail(
        **ConversationOut.model_validate(conversation).model_dump(),
        messages=[
            MessageOut(
                id=m.id,
                role=m.role,
                content=m.content,
                citations=m.citations,
                attachments=await hydrate_attachments(extractions, m.attachments),
                status=m.status,
                created_at=m.created_at,
                tools=tools.get(m.id, []),
                feedback=feedback[m.id].rating if m.id in feedback else None,
            )
            for m in messages
        ],
    )


@router.patch("/{conversation_id}")
async def rename_conversation(
    conversation_id: uuid.UUID, body: ConversationRename, user: UserDep, db: DbDep
) -> ConversationOut:
    conversation = await ConversationRepo(db, user.id).get(conversation_id)
    if conversation is None:
        raise not_found("Conversation")
    conversation.title = body.title
    await db.commit()
    return ConversationOut.model_validate(conversation)


@router.delete("/{conversation_id}", status_code=204)
async def delete_conversation(
    conversation_id: uuid.UUID, user: UserDep, services: ServicesDep, turns: TurnsDep, db: DbDep
) -> None:
    """Deletes the conversation with the invoices and reports that appear in no other one: once
    it is gone, nothing in the interface would let the user reach or delete them."""
    repo = ConversationRepo(db, user.id)
    if await repo.get(conversation_id) is None:
        raise not_found("Conversation")
    await turns.stop(conversation_id)  # an answer in progress could still add a report
    files = await repo.files_only_here(conversation_id)
    # Objects first, as for a single file: if storage fails, nothing is deleted and the request
    # can be repeated.
    for file in files:
        await services.storage.delete(file.storage_key)
    for file in files:
        await FileRepo(db, user.id).delete(file)
    await repo.delete(conversation_id)
    await db.commit()


@router.post("/{conversation_id}/messages", response_class=StreamingResponse)
async def send_message(
    conversation_id: uuid.UUID, body: MessageIn, user: UserDep, turns: TurnsDep
) -> StreamingResponse:
    stream = await turns.start(user.id, conversation_id, body.content, body.attachment_ids)
    return StreamingResponse(
        stream,
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )
