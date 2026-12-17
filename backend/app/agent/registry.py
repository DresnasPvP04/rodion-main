"""Tool registry. One Pydantic model per tool is the single source of the argument schema: it
generates the declaration sent to Gemini and validates what comes back."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from decimal import Decimal
from typing import Annotated, Any

from google.genai import types
from pydantic import BaseModel, BeforeValidator, ConfigDict, WithJsonSchema

from app.agent.context import ToolContext
from app.fiscal.money import to_decimal

ToolResult = dict[str, Any]

# Models send numbers as JSON numbers or strings; both go through str() into Decimal.
DecimalArg = Annotated[Decimal, BeforeValidator(to_decimal), WithJsonSchema({"type": "number"})]


class ToolArgs(BaseModel):
    """Base of argument models: unknown arguments are refused, not ignored."""

    model_config = ConfigDict(extra="forbid")


class ToolError(Exception):
    """An expected failure, reported to the model so that it can recover or explain."""

    def __init__(self, code: str, message: str, **details: Any) -> None:
        super().__init__(code)
        self.code = code
        self.message = message
        self.details = details


@dataclass(frozen=True)
class Tool[A: ToolArgs]:
    name: str
    label: str
    """Shown to the user while the tool runs."""
    description: str
    """Written for the model: when to use the tool, and when not to."""
    args_model: type[A]
    run: Callable[[A, ToolContext], Awaitable[ToolResult]]
    timeout: float = 30

    def declaration(self) -> types.FunctionDeclaration:
        schema = self.args_model.model_json_schema()
        return types.FunctionDeclaration(
            name=self.name,
            description=self.description,
            parameters=types.Schema.model_validate(to_gemini_schema(schema, schema)),
        )


_KEPT = ("description", "enum", "minimum", "maximum", "minItems", "maxItems")


def to_gemini_schema(node: dict[str, Any], root: dict[str, Any]) -> dict[str, Any]:
    """Pydantic's JSON Schema reduced to the subset Gemini accepts: no $ref, no anyOf."""
    if ref := node.get("$ref"):
        target = root["$defs"][ref.rsplit("/", 1)[-1]]
        return to_gemini_schema({**target, **{k: v for k, v in node.items() if k != "$ref"}}, root)
    if options := node.get("anyOf"):
        concrete = [o for o in options if o.get("type") != "null"]
        if len(concrete) != 1:
            raise ValueError("unions are not supported in tool arguments")
        merged = to_gemini_schema(
            {**concrete[0], **{k: v for k, v in node.items() if k != "anyOf"}}, root
        )
        return {**merged, "nullable": True} if len(concrete) < len(options) else merged
    result: dict[str, Any] = {"type": node["type"].upper()}
    result.update({k: node[k] for k in _KEPT if k in node})
    if node["type"] == "object":
        result["properties"] = {
            name: to_gemini_schema(child, root) for name, child in node["properties"].items()
        }
        result["required"] = node.get("required", [])
    if node["type"] == "array":
        result["items"] = to_gemini_schema(node["items"], root)
    return result


class ToolRegistry:
    def __init__(self, tools: list[Tool[Any]]) -> None:
        self._tools = {t.name: t for t in tools}
        if len(self._tools) != len(tools):
            raise ValueError("duplicate tool name")

    def get(self, name: str) -> Tool[Any] | None:
        return self._tools.get(name)

    def names(self) -> list[str]:
        return list(self._tools)

    def declarations(self) -> list[types.FunctionDeclaration]:
        return [t.declaration() for t in self._tools.values()]
