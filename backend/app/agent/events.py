"""Events of one turn and their SSE encoding (§5.7)."""

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from app.core.text import storable

KEEP_ALIVE = ": keep-alive\n\n"


@dataclass(frozen=True)
class Event:
    name: str
    data: dict[str, Any]

    def encode(self) -> str:
        # A lone surrogate in a model's text would fail the UTF-8 encoding of the whole response.
        data = json.dumps(storable(self.data), ensure_ascii=False)
        return f"event: {self.name}\ndata: {data}\n\n"


Emit = Callable[[Event], Awaitable[None]]
