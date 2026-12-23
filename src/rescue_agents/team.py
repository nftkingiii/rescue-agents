"""The agent team: a triage agent that sorts each ticket, and three specialists.

langgraph-supervisor connects them. langchain-mcp-adapters gives each agent its booking tools
from the FastMCP server, and only those (FR-022).

    async with open_team(server_or_url, model) as team:
        await team.handle("LIS-TKT-0001")
        reply = await team.reply("LIS-TKT-0001")
"""

from collections import Counter
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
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
PAUSE_BEFORE = [Agent.REFUND.value, Agent.REBOOKING.value]
SUPPORT_TOOL = "pass_to_support_person"
MAX_ROUNDS = 8  # times a ticket may be picked up again, per guest message
STEP_LIMIT = 40  # LangGraph steps in one round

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
    """What the guest was told since they last wrote, or "" if nothing yet."""
    writer = owner(messages)
    for message in reversed(since_guest_wrote(messages)):
        if (
            isinstance(message, AIMessage)
            and message.name == writer
            and METADATA_KEY_IS_HANDOFF_BACK not in message.response_metadata
            and (text := message.text.strip())
        ):
            return "" if text.startswith(BACK_TO_TRIAGE) else text
    return ""


StatusOf = Callable[[str], Awaitable[Status]]


def is_safety(messages: Sequence[AnyMessage], status: Status) -> bool:
    """A ticket that was ever sent to safety, or had a sign reported to any tool (FR-008)."""
    return status in (Status.SAFETY, Status.HANDED_OFF) or any(
        t.to == Agent.SAFETY for t in transfers(messages)
    )


def transfer_tool(destination: Agent, status_of: StatusOf) -> BaseTool:
    """The tool triage uses to pass a ticket to one specialist.

    It checks safety again in code. A ticket with a reported sign goes to the safety agent
    whichever transfer was called, and so does one that was ever a safety ticket (FR-003, FR-008).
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
    ) -> Command | str:
        messages = state["messages"]
        if not any(isinstance(m, ToolMessage) and m.name == "lookup_reservation" for m in messages):
            return "Not transferred. Read the ticket with lookup_reservation first."
        if len(messages[-1].tool_calls) > 1:
            return "Not transferred. Call one tool at a time, then transfer."
        signs = real_signs(safety_signs)
        known = is_safety(messages, await status_of(config["configurable"]["thread_id"]))
        goto = Agent.SAFETY if signs or known else destination
        note = ToolMessage(
            f"Transferred to the {goto} agent. Safety signs: {', '.join(signs) or 'none listed'}. "
            f"Reason: {reason}",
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


def support_tool(status_of: StatusOf) -> BaseTool:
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
        if is_safety(messages, await status_of(config["configurable"]["thread_id"])):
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
        status_of: StatusOf,
        model: BaseChatModel,
        log: list[Call],
        callbacks: Sequence[BaseCallbackHandler] = (),
    ) -> None:
        self.calls = log  # every booking call by every agent, in the order they happened
        self._status_of = status_of
        self._callbacks = list(callbacks)
        self._rounds: Counter[str] = Counter()
        workflow = create_supervisor(
            [
                create_agent(model, tools[agent], system_prompt=PROMPTS[agent], name=agent.value)
                for agent in SPECIALISTS
            ],
            model=model,
            tools=[
                *tools[Agent.TRIAGE],
                *(transfer_tool(agent, status_of) for agent in SPECIALISTS),
                support_tool(status_of),
            ],
            prompt=PROMPTS[Agent.TRIAGE],
            supervisor_name=Agent.TRIAGE.value,
            output_mode="full_history",
        )
        # Triage and safety run straight through. Refunds and rebookings pause first, so a batch
        # can put every guest in danger ahead of them (FR-025).
        self._graph = workflow.compile(checkpointer=InMemorySaver(), interrupt_before=PAUSE_BEFORE)

    async def sort(self, ticket_id: str, guest_says: str | None = None) -> None:
        """Triage a ticket, or a guest's next message on it.

        Hands the guest off at once if they are in danger. Otherwise stops before the refund or
        rebooking agent starts. After an error, call it again to carry on.
        """
        text = None
        if guest_says is not None:
            text = f"The guest on {ticket_id} wrote again:\n<guest>\n{guest_says}\n</guest>"
        elif not await self.messages(ticket_id):
            text = f"Ticket {ticket_id} is open."
        if text:
            self._rounds[ticket_id] = 0
            await self._run(ticket_id, {"messages": [HumanMessage(text)]})
        while not set(await self._next(ticket_id)) & set(PAUSE_BEFORE):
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

    async def _carry_on(self, ticket_id: str) -> bool:
        """Do one more round. False if the ticket needs nothing more."""
        if await self._next(ticket_id):
            work = None  # from the pause, or from where an error stopped it
        elif await self._unsolved(ticket_id):
            work = {"messages": [HumanMessage(NOT_DONE)]}
        else:
            return False
        if self._rounds[ticket_id] == MAX_ROUNDS:
            raise GaveUp(f"Not solved after {MAX_ROUNDS} more rounds. A person has to look at it.")
        self._rounds[ticket_id] += 1
        await self._run(ticket_id, work)
        return True

    async def _run(self, ticket_id: str, work: dict[str, Any] | None) -> None:
        await self._graph.ainvoke(work, self._config(ticket_id))

    def _config(self, ticket_id: str) -> RunnableConfig:
        return {
            "configurable": {"thread_id": ticket_id},
            "recursion_limit": STEP_LIMIT,
            "callbacks": self._callbacks,
        }

    async def _next(self, ticket_id: str) -> tuple[str, ...]:
        """The agents still to run. Empty when the graph has come to an end."""
        return (await self._graph.aget_state(self._config(ticket_id))).next

    async def _unsolved(self, ticket_id: str) -> bool:
        messages = await self.messages(ticket_id)
        status = await self._status_of(ticket_id)
        if status == Status.SAFETY or not answer_to_guest(messages):
            return True
        return status == Status.OPEN and owner(messages) != Agent.TRIAGE


@asynccontextmanager
async def open_team(
    server: FastMCP | str, model: BaseChatModel, callbacks: Sequence[BaseCallbackHandler] = ()
) -> AsyncIterator[Team]:
    """Connect the agents to the booking tools, on a server object or at a URL."""
    log: list[Call] = []
    async with Client(server) as client:

        async def status_of(ticket_id: str) -> Status:
            result = await client.call_tool("lookup_reservation", {"ticket_id": ticket_id})
            return Status(result.structured_content["status"])

        tools = {}
        for agent in Agent:
            loaded = await load_mcp_tools(client.session, tool_interceptors=[watch(agent, log)])
            tools[agent] = [t for t in loaded if t.name in ALLOWED_TOOLS[agent]]
        yield Team(tools, status_of, model, log, callbacks)
