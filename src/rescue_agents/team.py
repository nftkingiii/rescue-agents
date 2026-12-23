"""The agent team: a triage agent that sorts each ticket, and three specialists.

langgraph-supervisor connects them. langchain-mcp-adapters gives each agent its booking tools
from the FastMCP server, and only those (FR-022).

    async with open_team(server_or_url, model) as team:
        await team.handle("LIS-TKT-0001")
        reply = await team.reply("LIS-TKT-0001")
"""

import json
from collections import Counter
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Annotated, Any

from fastmcp import Client, FastMCP
from langchain.agents import create_agent
from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool, InjectedToolCallId, tool
from langchain_mcp_adapters.tools import load_mcp_tools
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.errors import GraphRecursionError
from langgraph.prebuilt import InjectedState
from langgraph.types import Command
from langgraph_supervisor import create_supervisor
from langgraph_supervisor.handoff import (
    METADATA_KEY_HANDOFF_DESTINATION,
    METADATA_KEY_IS_HANDOFF_BACK,
)
from mcp.types import CallToolResult, TextContent

from rescue_agents.policy import ALLOWED_TOOLS, Agent, SafetySign, real_signs
from rescue_agents.prompts import BACK_TO_TRIAGE, PROMPTS
from rescue_agents.records import Status

SPECIALISTS = (Agent.SAFETY, Agent.REFUND, Agent.REBOOKING)
# Refunds and rebookings wait, so a batch can put every guest in danger ahead of them (FR-025).
PAUSE_BEFORE = [Agent.REFUND.value, Agent.REBOOKING.value]
SUPPORT_TOOL = "pass_to_support_person"
MAX_ROUNDS = 8  # times a ticket may be picked up again, per guest message
STEP_LIMIT = 25  # LangGraph steps in one round, about 12 model calls. A normal round needs 3.

NOT_DONE = (
    "This ticket isn't finished. Either no home, refund or handoff is recorded, or nobody has "
    "answered the guest's newest message. Transfer it to the agent who should do that now. "
    "If a safety sign was found, it must go to the safety agent."
)

TRANSFER_WHEN = {
    Agent.SAFETY: "The guest describes a safety sign, or you can't tell whether they are safe.",
    Agent.REFUND: "The guest is safe and turns down another home, or no home passes.",
    Agent.REBOOKING: "The guest is safe and needs a place to stay, or hasn't decided.",
}


class GaveUp(Exception):
    """The team couldn't finish a ticket, so a person has to look at it."""


@dataclass(frozen=True)
class Call:
    """One use of a booking tool, noted as it happens."""

    ticket_id: str
    agent: str
    tool: str
    arguments: dict
    accepted: bool
    answer: str


@dataclass(frozen=True)
class Transfer:
    to: Agent
    reason: str


@dataclass
class Memory:
    """What the team has to remember about its tickets, apart from the booking records.

    It can be pickled, so a run can stop today and carry on tomorrow.
    """

    saver: InMemorySaver = field(default_factory=InMemorySaver)  # the conversations
    calls: list[Call] = field(default_factory=list)  # every booking call, in order
    rounds: Counter[str] = field(default_factory=Counter)  # since the guest last wrote

    def __getstate__(self) -> dict[str, Any]:
        # The saver itself holds locks and lambdas. Its dictionaries hold the conversations.
        kept = {name: dict(v) for name, v in vars(self.saver).items() if isinstance(v, dict)}
        return {"saver": kept, "calls": self.calls, "rounds": self.rounds}

    def __setstate__(self, state: dict[str, Any]) -> None:
        self.saver = InMemorySaver()
        for name, kept in state["saver"].items():
            getattr(self.saver, name).update(kept)
        self.calls, self.rounds = state["calls"], state["rounds"]


def transfers(messages: Sequence[AnyMessage]) -> list[Transfer]:
    """Where triage sent the ticket and why, in order."""
    return [
        Transfer(Agent(m.response_metadata[METADATA_KEY_HANDOFF_DESTINATION]), m.artifact)
        for m in messages
        if isinstance(m, ToolMessage) and METADATA_KEY_HANDOFF_DESTINATION in m.response_metadata
    ]


def since_guest_wrote(messages: Sequence[AnyMessage]) -> Sequence[AnyMessage]:
    """The part of a conversation after the guest's newest message."""
    for i in range(len(messages) - 1, -1, -1):
        if isinstance(messages[i], HumanMessage) and messages[i].text != NOT_DONE:
            return messages[i + 1 :]
    return messages


def owner(messages: Sequence[AnyMessage]) -> Agent | None:
    """Who answers the guest's newest message: the last specialist it was sent to, or triage once
    it has passed them to a support person."""
    for m in reversed(since_guest_wrote(messages)):
        if isinstance(m, ToolMessage):
            if METADATA_KEY_HANDOFF_DESTINATION in m.response_metadata:
                return Agent(m.response_metadata[METADATA_KEY_HANDOFF_DESTINATION])
            if m.name == SUPPORT_TOOL and m.text.startswith("Passed"):
                return Agent.TRIAGE
    return None


def answer_to_guest(messages: Sequence[AnyMessage]) -> str:
    """What the guest was told since they last wrote, or "" if nothing yet.

    A note back to triage is never an answer, however the model writes it. Text beside a tool call
    isn't either, because the job isn't done at that point.
    """
    writer = owner(messages)
    for message in reversed(since_guest_wrote(messages)):
        if (
            isinstance(message, AIMessage)
            and message.name == writer
            and METADATA_KEY_IS_HANDOFF_BACK not in message.response_metadata
            and not message.tool_calls
            and (text := message.text.strip())
        ):
            return "" if BACK_TO_TRIAGE.strip(":").lower() in text.lower() else text
    return ""


class Desk:
    """The booking calls that the code makes itself, so they cost no model call."""

    def __init__(self, client: Client, log: list[Call]) -> None:
        self._client = client
        self._log = log

    async def reservation(self, ticket_id: str) -> str:
        """The reservation as JSON, just as lookup_reservation gives it to an agent."""
        result = await self._client.call_tool("lookup_reservation", {"ticket_id": ticket_id})
        return result.content[0].text

    async def first_look(self, ticket_id: str) -> str:
        """The reservation for triage, noted like a call of its own. The checks that the code
        makes later on aren't noted."""
        answer = await self.reservation(ticket_id)
        arguments = {"ticket_id": ticket_id}
        self._log.append(
            Call(ticket_id, Agent.TRIAGE, "lookup_reservation", arguments, True, answer)
        )
        return answer

    async def status(self, ticket_id: str) -> Status:
        return Status(json.loads(await self.reservation(ticket_id))["status"])

    async def tell_host(self, ticket_id: str, message: str) -> bool:
        """Send triage's message to the host, once, if the host hasn't cancelled (FR-028).

        Nobody waits for the host, so a refusal never holds up the guest.
        """
        booking = json.loads(await self.reservation(ticket_id))
        if booking["messages_to_host"] or booking["ticket"]["host_cancelled_at"]:
            return False
        arguments = {"ticket_id": ticket_id, "message": message, "safety_signs": []}
        result = await self._client.call_tool("message_host", arguments, raise_on_error=False)
        answer = result.content[0].text
        sent = not result.is_error
        self._log.append(Call(ticket_id, Agent.TRIAGE, "message_host", arguments, sent, answer))
        return sent


def is_safety(messages: Sequence[AnyMessage], status: Status) -> bool:
    """A ticket that was ever sent to safety, or had a sign reported to any tool (FR-008)."""
    return status in (Status.SAFETY, Status.HANDED_OFF) or any(
        t.to == Agent.SAFETY for t in transfers(messages)
    )


def transfer_tool(destination: Agent, desk: Desk) -> BaseTool:
    """The tool triage uses to pass a ticket to one specialist.

    It checks safety again in code. A ticket with a reported sign goes to the safety agent
    whichever transfer was called, and so does one that was ever a safety ticket (FR-003, FR-008).
    The host is told only after that check, because the host may be the danger.
    """

    @tool(f"transfer_to_{destination}", description=TRANSFER_WHEN[destination])
    async def transfer(
        safety_signs: Annotated[
            list[SafetySign | str], "Every safety sign in the guest's messages, or [] if none."
        ],
        reason: Annotated[str, "What the guest needs and why, for the specialist."],
        state: Annotated[dict[str, Any], InjectedState],
        tool_call_id: Annotated[str, InjectedToolCallId],
        config: RunnableConfig,
        message_to_host: Annotated[
            str | None,
            "Only if the guest can't get in, host_cancelled_at is empty and messages_to_host is "
            "empty: tell the host which reservation it is and that there is no working access. "
            "Don't quote the guest, and never say where they are or are going, or how to reach "
            "them. Leave it out if there is any safety sign.",
        ] = None,
    ) -> Command | str:
        messages = state["messages"]
        if len(messages[-1].tool_calls) > 1:
            return "Not transferred. Call one tool at a time, then transfer."
        signs = real_signs(safety_signs)
        ticket_id = config["configurable"]["thread_id"]
        known = is_safety(messages, await desk.status(ticket_id))
        goto = Agent.SAFETY if signs or known else destination
        told = (
            goto != Agent.SAFETY
            and real_signs([message_to_host or ""])  # a model may write "None" here too
            and await desk.tell_host(ticket_id, message_to_host)
        )
        note = ToolMessage(
            f"Transferred to the {goto} agent. Safety signs: {', '.join(signs) or 'none listed'}. "
            f"Reason: {reason}{' The host has been told.' if told else ''}",
            name=f"transfer_to_{destination}",
            tool_call_id=tool_call_id,
            artifact=reason,
            response_metadata={METADATA_KEY_HANDOFF_DESTINATION: goto.value},
        )
        return Command(
            goto=goto, graph=Command.PARENT, update={**state, "messages": [*messages, note]}
        )

    transfer.metadata = {METADATA_KEY_HANDOFF_DESTINATION: destination}
    return transfer


def support_tool(desk: Desk) -> BaseTool:
    @tool(SUPPORT_TOOL)
    async def pass_to_support_person(
        reason: Annotated[str, "Why the agents can't finish this ticket."],
        tried: Annotated[str, "What has been tried so far."],
        state: Annotated[dict[str, Any], InjectedState],
        config: RunnableConfig,
    ) -> str:
        """Pass a safe guest to a support person when the agents can't finish the ticket (FR-027).

        Only for a stay that doesn't qualify, a tool that failed twice, a booking that doesn't
        match the message, or a guest who has had an answer and doesn't accept it. Never for a
        guest who is or might be in danger.
        """
        messages = state["messages"]
        if len(messages[-1].tool_calls) > 1:
            return "Refused. Call one tool at a time."
        if is_safety(messages, await desk.status(config["configurable"]["thread_id"])):
            return "Refused. This is a safety ticket, so use transfer_to_safety."
        return "Passed to a support person. Tell the guest in one or two sentences, then stop."

    return pass_to_support_person


def watch(agent: Agent, log: list[Call]):
    """Notes every booking call, and keeps an agent on the ticket it is working on."""

    async def interceptor(request, handler):
        current = request.runtime.config["configurable"]["thread_id"]
        asked = request.args.get("ticket_id")
        if asked == current:
            result = await handler(request)
        else:
            text = f"You are working on {current}, not {asked}. Use {current}."
            result = CallToolResult(content=[TextContent(type="text", text=text)], isError=True)
        answer = " ".join(c.text for c in result.content if isinstance(c, TextContent))
        log.append(Call(current, agent, request.name, request.args, not result.isError, answer))
        return result

    return interceptor


class Team:
    """The four agents. Each ticket has its own conversation, so guests never mix."""

    def __init__(
        self,
        tools: dict[Agent, list[BaseTool]],
        desk: Desk,
        model: BaseChatModel,
        memory: Memory,
        callbacks: Sequence[BaseCallbackHandler] = (),
    ) -> None:
        self.calls = memory.calls  # every booking call by every agent, in order
        self._desk = desk
        self._callbacks = list(callbacks)
        self._rounds = memory.rounds
        workflow = create_supervisor(
            [
                create_agent(model, tools[agent], system_prompt=PROMPTS[agent], name=agent.value)
                for agent in SPECIALISTS
            ],
            model=model,
            tools=[
                *tools[Agent.TRIAGE],
                *(transfer_tool(agent, desk) for agent in SPECIALISTS),
                support_tool(desk),
            ],
            prompt=PROMPTS[Agent.TRIAGE],
            supervisor_name=Agent.TRIAGE.value,
            output_mode="full_history",
        )
        # It also stops after each specialist. The booking records show whether the ticket is done,
        # so triage is asked again only if it isn't.
        self._graph = workflow.compile(
            checkpointer=memory.saver,
            interrupt_before=PAUSE_BEFORE,
            interrupt_after=[agent.value for agent in SPECIALISTS],
        )

    async def sort(self, ticket_id: str, guest_says: str | None = None) -> None:
        """Triage a ticket, or a guest's next message on it.

        Hands the guest off at once if they are in danger. Otherwise stops before the refund or
        rebooking agent starts. After an error, call it again to carry on.
        """
        text = None
        if guest_says is not None:
            text = f"The guest on {ticket_id} wrote again:\n<guest>\n{guest_says}\n</guest>"
        elif not await self.messages(ticket_id):
            text = (
                f"Ticket {ticket_id} is open. This is what lookup_reservation gives for it now:\n"
                f"<reservation>\n{await self._desk.first_look(ticket_id)}\n</reservation>"
            )
        if text:
            self._rounds[ticket_id] = 0
            await self._run(ticket_id, {"messages": [HumanMessage(text)]})
        while not await self._is_paused(ticket_id):
            if not await self._carry_on(ticket_id):
                return

    async def finish(self, ticket_id: str) -> None:
        """Let the specialists work until the guest has an outcome and an answer."""
        while await self._carry_on(ticket_id):
            pass

    async def handle(self, ticket_id: str, guest_says: str | None = None) -> None:
        """Do a whole ticket, or answer the guest's next message on it."""
        await self.sort(ticket_id, guest_says)
        await self.finish(ticket_id)

    async def messages(self, ticket_id: str) -> list[AnyMessage]:
        state = await self._graph.aget_state(self._config(ticket_id))
        return state.values.get("messages", [])

    async def reply(self, ticket_id: str) -> str:
        """What the team told the guest since they last wrote."""
        return answer_to_guest(await self.messages(ticket_id))

    async def is_sorted(self, ticket_id: str) -> bool:
        """Triage is done with it: a specialist is next, or nothing is."""
        return await self._is_paused(ticket_id) or await self.is_solved(ticket_id)

    async def is_solved(self, ticket_id: str) -> bool:
        """The guest has an outcome in the booking records and an answer, or a support person."""
        messages = await self.messages(ticket_id)
        status = await self._desk.status(ticket_id)
        if status == Status.SAFETY or not answer_to_guest(messages):
            return False
        return status != Status.OPEN or owner(messages) == Agent.TRIAGE

    async def _carry_on(self, ticket_id: str) -> bool:
        """Do one more round. False if the ticket needs nothing more."""
        if await self.is_solved(ticket_id):
            return False
        # Go on from a pause, or from where an error stopped it. At the end, say what is missing.
        ended = not await self._next(ticket_id)
        work = {"messages": [HumanMessage(NOT_DONE)]} if ended else None
        if self.gave_up(ticket_id):
            raise GaveUp(f"Not solved after {MAX_ROUNDS} more rounds. A person has to look at it.")
        await self._run(ticket_id, work)
        self._rounds[ticket_id] += 1  # a round that broke off, say at a daily limit, doesn't count
        return True

    async def _run(self, ticket_id: str, work: dict[str, Any] | None) -> None:
        try:
            await self._graph.ainvoke(work, self._config(ticket_id))
        except GraphRecursionError as error:
            self._rounds[ticket_id] = MAX_ROUNDS  # it would only go round again
            raise GaveUp("An agent kept calling tools without an end.") from error

    def _config(self, ticket_id: str) -> RunnableConfig:
        return {
            "configurable": {"thread_id": ticket_id},
            "recursion_limit": STEP_LIMIT,
            "callbacks": self._callbacks,
        }

    async def _next(self, ticket_id: str) -> tuple[str, ...]:
        """The agents still to run. Empty when the graph has come to an end."""
        return (await self._graph.aget_state(self._config(ticket_id))).next

    def gave_up(self, ticket_id: str) -> bool:
        return self._rounds[ticket_id] >= MAX_ROUNDS

    async def _is_paused(self, ticket_id: str) -> bool:
        return bool(set(await self._next(ticket_id)) & set(PAUSE_BEFORE))


@asynccontextmanager
async def open_team(
    server: FastMCP | str,
    model: BaseChatModel,
    callbacks: Sequence[BaseCallbackHandler] = (),
    memory: Memory | None = None,
) -> AsyncIterator[Team]:
    """Connect the agents to the booking tools, on a server object or at a URL.

    Pass the memory of an earlier team, with the same booking records, to carry on its tickets.
    """
    memory = memory or Memory()
    async with Client(server) as client:
        tools = {}
        for agent in Agent:
            loaded = await load_mcp_tools(
                client.session, tool_interceptors=[watch(agent, memory.calls)]
            )
            tools[agent] = [t for t in loaded if t.name in ALLOWED_TOOLS[agent]]
        # Triage sends the host message with the transfer, so it doesn't need a call of its own.
        tools[Agent.TRIAGE] = [t for t in tools[Agent.TRIAGE] if t.name != "message_host"]
        yield Team(tools, Desk(client, memory.calls), model, memory, callbacks)
