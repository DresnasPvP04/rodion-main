"""Every declaration must use only what the Gemini schema subset has."""

import pytest
from google.genai import types

from app.agent.registry import to_gemini_schema
from app.tools import make_registry

TOOLS = make_registry()


@pytest.mark.parametrize("name", TOOLS.names())
def test_declaration_is_accepted_by_the_sdk(name):
    declaration = TOOLS.get(name).declaration()
    types.GenerateContentConfig(tools=[types.Tool(function_declarations=[declaration])])
    assert len(declaration.description) > 80

    def walk(schema: types.Schema) -> None:
        assert schema.type
        assert schema.any_of is None
        assert schema.ref is None
        for child in (schema.properties or {}).values():
            walk(child)
        if schema.items:
            walk(schema.items)

    walk(declaration.parameters)


def test_expected_tools_and_no_identity_argument():
    assert set(TOOLS.names()) == {
        "search_fiscal_law", "get_article", "calculate_vat", "extract_invoice_data",
        "generate_vat_report",
    }  # fmt: skip
    for name in TOOLS.names():
        properties = TOOLS.get(name).declaration().parameters.properties
        assert not {"user_id", "owner", "owner_id", "email"} & set(properties)


def test_optional_and_nested_arguments():
    schema = TOOLS.get("generate_vat_report").declaration().parameters
    assert schema.required == ["title"]
    assert schema.properties["lines"].nullable
    line = schema.properties["lines"].items
    assert line.properties["amount_ht"].type == types.Type.NUMBER
    assert set(line.required) == {"label", "amount_ht", "rate_percent"}


def test_unions_are_refused():
    with pytest.raises(ValueError, match="unions"):
        to_gemini_schema({"anyOf": [{"type": "string"}, {"type": "integer"}]}, {})
