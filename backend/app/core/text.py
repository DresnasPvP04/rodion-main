"""Characters that cannot be stored.

PostgreSQL refuses U+0000 in text and in JSONB, and no UTF-8 encoder accepts a lone surrogate.
Both can arrive in a request, in what a model writes and in text read from a document. They carry
no meaning, so they are removed rather than turned into an error.
"""

import re
from typing import Any

_UNSTORABLE = re.compile("[\x00\ud800-\udfff]")


def storable(value: Any) -> Any:
    """`value` without those characters, at any depth of lists and dictionaries."""
    if isinstance(value, str):
        return _UNSTORABLE.sub("", value) if _UNSTORABLE.search(value) else value
    if isinstance(value, dict):
        return {storable(k): storable(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [storable(v) for v in value]
    return value
