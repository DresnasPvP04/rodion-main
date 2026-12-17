"""The v1 tools. None of them acts on an external system. A tool that would (send, submit, pay,
delete user data) needs an explicit user-approval step designed first (§6.1)."""

from app.agent.registry import ToolRegistry


def make_registry() -> ToolRegistry:
    from app.tools.invoices import EXTRACT_INVOICE
    from app.tools.knowledge import GET_ARTICLE, SEARCH
    from app.tools.reports import GENERATE_REPORT
    from app.tools.vat import CALCULATE_VAT

    return ToolRegistry([SEARCH, GET_ARTICLE, CALCULATE_VAT, EXTRACT_INVOICE, GENERATE_REPORT])
