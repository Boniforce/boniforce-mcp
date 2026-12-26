"""Directory rules: tools describe themselves and do not steer the assistant."""
import re

import pytest

PAID_TOOLS = {
    "search_companies": "1 credit",
    "search_companies_advanced": "5 credits",
    "create_report": "75 credits",
    "get_financial_data": "25 credits",
    "get_financial_analysis": "50 credits",
    "get_company_shareholders": "25 credits",
    "get_company_holdings": "25 credits",
}
STEERING = re.compile(
    r"mandatory|precondition|\bmust\b|\bnever\b|\bdo not\b|\bimmediately\b|\balways\b|⚠|\*\*",
    re.IGNORECASE,
)


@pytest.fixture
async def tools():
    from boniforce_mcp.server import _make_mcp

    return {tool.name: tool for tool in await _make_mcp().list_tools()}


async def test_descriptions_do_not_steer_the_assistant(tools):
    assert len(tools) == 23
    for name, tool in tools.items():
        assert tool.description, name
        assert not STEERING.search(tool.description), name
        assert len(name) <= 64


async def test_paid_tools_state_their_cost(tools):
    for name, cost in PAID_TOOLS.items():
        assert cost in " ".join(tools[name].description.split()), name


def test_server_instructions_do_not_steer_the_assistant():
    from boniforce_mcp.server import _make_mcp

    assert not STEERING.search(_make_mcp().instructions)
