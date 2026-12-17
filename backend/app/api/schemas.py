import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, EmailStr, Field, StringConstraints

from app.core.text import storable

# Written last in an Annotated: it then runs first, and what is left must still satisfy the
# constraints written before it.
Storable = BeforeValidator(storable)


class Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class RegisterIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=10, max_length=128)
    invite_code: str | None = Field(None, max_length=200)


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(max_length=128)


class UserOut(Out):
    id: uuid.UUID
    email: str
    role: str


class TokenOut(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"  # noqa: S105
    user: UserOut


Title = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200), Storable]


class ConversationCreate(BaseModel):
    title: Title = ""


class ConversationRename(BaseModel):
    title: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200), Storable
    ]


class ConversationOut(Out):
    id: uuid.UUID
    title: str
    created_at: datetime
    updated_at: datetime


class MessageOut(BaseModel):
    id: uuid.UUID
    role: str
    content: str
    citations: list[dict[str, Any]]
    attachments: list[dict[str, Any]]
    status: str
    created_at: datetime
    tools: list[str] = []
    feedback: str | None = None


class ConversationDetail(ConversationOut):
    messages: list[MessageOut]


class MessageIn(BaseModel):
    content: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=8000), Storable
    ]
    attachment_ids: list[uuid.UUID] = Field(default_factory=list, max_length=5)


class FileOut(Out):
    id: uuid.UUID
    kind: str
    filename: str
    mime_type: str
    size_bytes: int
    created_at: datetime


class FeedbackIn(BaseModel):
    rating: Literal["up", "down"]
    comment: (
        Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000), Storable] | None
    ) = None
