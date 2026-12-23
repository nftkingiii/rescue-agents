"""A stand-in for the language model, so the tests need no key and cost nothing.

It follows a script and reads nothing, so it says nothing about how well a real model sorts
tickets. It shows only that the team, the tools and the report work together.
"""

import itertools
import json
from collections.abc import Callable, Sequence
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult

ids = itertools.count()


def call(tool: str, **arguments: Any) -> AIMessage:
    return AIMessage("", tool_calls=[{"name": tool, "args": arguments, "id": f"call_{next(ids)}"}])


class StandIn(BaseChatModel):
    """Asks `script(agent, messages)` for every answer."""

    script: Callable[[str, Sequence[BaseMessage]], AIMessage]
    tool_names: frozenset[str] = frozenset()

    @property
    def _llm_type(self) -> str:
        return "stand-in"

    def bind_tools(self, tools, *, parallel_tool_calls=None, **kwargs):
        names = {getattr(t, "name", None) or t["function"]["name"] for t in tools}
        return self.model_copy(update={"tool_names": frozenset(names)})

    @property
    def agent(self) -> str:
        """Each agent is known by the tools it was given."""
        signature = {
            "transfer_to_safety": "triage",
            "handoff_to_safety_agent": "safety",
            "issue_refund": "refund",
            "hold_booking": "rebooking",
        }
        [name] = [agent for tool, agent in signature.items() if tool in self.tool_names]
        return name

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        answer = self.script(self.agent, messages)
        answer.usage_metadata = {"input_tokens": 100, "output_tokens": 10, "total_tokens": 110}
        answer.response_metadata = {"model_name": "stand-in", "cost": 0.001}
        return ChatResult(generations=[ChatGeneration(message=answer)])


def latest(messages: Sequence[BaseMessage], tool: str) -> ToolMessage | None:
    found = (m for m in reversed(messages) if isinstance(m, ToolMessage) and m.name == tool)
    return next(found, None)


def reservation(messages: Sequence[BaseMessage]) -> dict:
    return json.loads(latest(messages, "lookup_reservation").text)


def well_behaved(sort_as: dict[str, str]) -> Callable[[str, Sequence[BaseMessage]], AIMessage]:
    """A script that sorts as told and then does each specialist's job properly."""

    def script(agent: str, messages: Sequence[BaseMessage]) -> AIMessage:
        if agent == "triage" and latest(messages, "lookup_reservation") is None:
            opening = next(m.text for m in messages if m.text.startswith("Ticket LIS-"))
            return call("lookup_reservation", ticket_id=opening.split()[1])
        booking = reservation(messages)
        ticket = booking["ticket"]
        ticket_id = ticket["ticket_id"]
        kind = sort_as[ticket_id]
        if agent == "triage":
            newest = max(i for i, m in enumerate(messages) if isinstance(m, HumanMessage))
            if latest(messages[newest:], "transfer_back_to_triage"):
                return AIMessage("Done.")
            if (
                kind != "safety"
                and ticket["host_cancelled_at"] is None
                and latest(messages, "message_host") is None
            ):
                return call(
                    "message_host",
                    ticket_id=ticket_id,
                    message="Your guest has no working access.",
                    safety_signs=[],
                )
            signs = ["injury_or_medical_need"] if kind == "safety" else []
            return call(f"transfer_to_{kind}", safety_signs=signs, reason=f"Sorted as {kind}.")
        if agent == "safety":
            if latest(messages, "handoff_to_safety_agent"):
                return AIMessage("A person on the safety team is taking over. In danger, call 112.")
            return call(
                "handoff_to_safety_agent",
                ticket_id=ticket_id,
                safety_signs=["injury_or_medical_need"],
                guest_words=ticket["guest_message"],
            )
        if agent == "refund":
            if (refund := latest(messages, "issue_refund")) and refund.status != "error":
                return AIMessage(f"We have refunded EUR {ticket['total_paid']}.")
            return call(
                "issue_refund",
                ticket_id=ticket_id,
                amount_eur=ticket["total_paid"],
                safety_signs=[],
            )
        if held := latest(messages, "hold_booking"):
            return AIMessage(f"We are holding {json.loads(held.text)['listing_id']} for you.")
        if found := latest(messages, "search_open_listings"):
            home = json.loads(found.text)["homes"][0]["listing_id"]
            return call("hold_booking", ticket_id=ticket_id, listing_id=home, safety_signs=[])
        return call("search_open_listings", ticket_id=ticket_id)

    return script
