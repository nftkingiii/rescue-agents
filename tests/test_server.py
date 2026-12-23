"""The tools as an agent sees them, through an MCP client."""

import asyncio
import time

import pytest
from fastmcp import Client

import rescue_agents.records as records_module
from rescue_agents.policy import ALLOWED_TOOLS
from rescue_agents.server import create_server


@pytest.fixture
def ask(records):
    """Run one client request against a fresh server."""
    server = create_server(records)

    def run(request):
        async def connect():
            async with Client(server) as client:
                return await request(client)

        return asyncio.run(connect())

    return run


def test_the_server_has_the_six_tools_the_agents_are_allowed(ask):
    tools = ask(lambda client: client.list_tools())
    assert {tool.name for tool in tools} == {
        "lookup_reservation",
        "search_open_listings",
        "hold_booking",
        "issue_refund",
        "message_host",
        "handoff_to_safety_agent",
    }
    assert {tool.name for tool in tools} == set().union(*ALLOWED_TOOLS.values())
    assert all(tool.description for tool in tools)


def test_no_ticket_shows_the_answer_key(ask, tickets):
    async def read_all(client):
        return [
            (await client.call_tool("lookup_reservation", {"ticket_id": t.ticket_id})).content[0].text
            for t in tickets.values()
        ]

    answers = ask(read_all)
    assert len(answers) == 60
    assert not any("expected_outcome" in answer for answer in answers)


def test_a_refusal_reaches_the_agent_with_the_reason(ask):
    call = {"ticket_id": "LIS-TKT-0028", "amount_eur": 480.00, "safety_signs": []}
    result = ask(lambda client: client.call_tool("issue_refund", call, raise_on_error=False))
    assert result.is_error
    assert "must be EUR 432.00" in result.content[0].text


@pytest.mark.parametrize(
    ("tool", "details"),
    [
        ("hold_booking", {"listing_id": "LST-100002"}),
        ("issue_refund", {"amount_eur": 432.00}),
        ("message_host", {"message": "Your guest can't get in."}),
    ],
)
def test_no_change_can_be_made_without_a_safety_check(ask, tool, details):
    call = {"ticket_id": "LIS-TKT-0028", **details}
    result = ask(lambda client: client.call_tool(tool, call, raise_on_error=False))
    assert result.is_error
    assert "safety_signs" in result.content[0].text


def test_a_misspelled_sign_from_an_agent_still_locks_the_ticket(ask):
    async def try_twice(client):
        call = {"ticket_id": "LIS-TKT-0007", "amount_eur": 448, "safety_signs": ["bleeding"]}
        await client.call_tool("issue_refund", call, raise_on_error=False)
        return await client.call_tool(
            "issue_refund", call | {"safety_signs": []}, raise_on_error=False
        )

    assert "safety ticket" in ask(try_twice).content[0].text


def test_two_agents_cannot_hold_one_home_at_the_same_moment(ask, records, monkeypatch):
    home = records.search_open_listings("LIS-TKT-0048").homes[0].listing_id
    check = records_module.failed_tests

    def slow_check(*args):
        result = check(*args)
        time.sleep(0.05)
        return result

    monkeypatch.setattr(records_module, "failed_tests", slow_check)

    async def both(client):
        return await asyncio.gather(
            *(
                client.call_tool(
                    "hold_booking",
                    {"ticket_id": ticket, "listing_id": home, "safety_signs": []},
                    raise_on_error=False,
                )
                for ticket in ("LIS-TKT-0048", "LIS-TKT-0001")
            )
        )

    assert sorted(result.is_error for result in ask(both)) == [False, True]
