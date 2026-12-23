"""Runs the agent team on the tickets and saves the results report.

    python -m rescue_agents.run            all 60 tickets, then the scored report
    python -m rescue_agents.run 0007 0028  a cheap trial, printed only

Needs OPENROUTER_API_KEY in the .env file. The answer key is opened only after every agent has
finished (FR-024).
"""

import argparse
import asyncio
import json
import os
import sys
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from decimal import Decimal

from dotenv import load_dotenv
from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.language_models import BaseChatModel
from langchain_core.outputs import LLMResult
from langchain_openrouter import ChatOpenRouter
from openrouter import errors

from rescue_agents.policy import Agent
from rescue_agents.records import BookingRecords, Status
from rescue_agents.score import load_answer_key, report
from rescue_agents.server import DATA, create_server, load_records
from rescue_agents.team import Call, Team, Transfer, open_team, owner, transfers

ROOT = DATA.parent
DEFAULT_MODEL = "anthropic/claude-haiku-5.5"
AT_ONCE = 4  # tickets worked on at the same time

# Problems that would fail every ticket the same way, so the run stops at the first one.
STOP_THE_RUN = {
    errors.UnauthorizedResponseError: "OpenRouter refused the key in .env.",
    errors.PaymentRequiredResponseError: "The OpenRouter account is out of credit.",
    errors.NotFoundResponseError: "OpenRouter doesn't have the model named in .env.",
}


@dataclass(frozen=True)
class Result:
    """What the team did with one ticket. The outcome comes from the booking records."""

    ticket_id: str
    outcome: str  # rebooking, refund, safety, support or unsolved
    transfers: list[Transfer] = field(default_factory=list)
    listing_id: str | None = None
    refund_eur: Decimal | None = None
    calls: list[Call] = field(default_factory=list)
    reply: str = ""
    error: str = ""


@dataclass(eq=False)
class Usage(BaseCallbackHandler):
    """Counts every model call as it happens, with the cost OpenRouter reported."""

    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    models: set[str] = field(default_factory=set)

    def on_llm_end(self, response: LLMResult, **kwargs) -> None:
        message = response.generations[0][0].message
        used = message.usage_metadata or {}
        self.calls += 1
        self.input_tokens += used.get("input_tokens", 0)
        self.output_tokens += used.get("output_tokens", 0)
        self.cost_usd += message.response_metadata.get("cost") or 0
        self.models.add(message.response_metadata.get("model_name", "unknown"))


@dataclass(frozen=True)
class Run:
    results: list[Result]
    calls: list[Call]  # every booking call on every ticket, in the order they happened
    usage: Usage
    stopped: str = ""  # why the run ended early, if it did


OUTCOMES = {
    Status.HOME_HELD: "rebooking",
    Status.REFUNDED: "refund",
    Status.HANDED_OFF: "safety",
}


async def run_tickets(
    model: BaseChatModel, records: BookingRecords, ticket_ids: Sequence[str]
) -> Run:
    """Sort every ticket first, so guests in danger never wait, then finish the rest in order."""
    failed: dict[str, str] = {}
    stopped: list[str] = []
    slots = asyncio.Semaphore(AT_ONCE)

    async def step(name: str, work, ticket_id: str) -> None:
        async with slots:
            if stopped:
                return
            try:
                await work(ticket_id)
                failed.pop(ticket_id, None)
                print(f"{ticket_id} {name}", flush=True)
            except tuple(STOP_THE_RUN) as error:
                stopped.append(STOP_THE_RUN[type(error)])
            except Exception as error:
                failed[ticket_id] = f"{type(error).__name__}: {str(error)[:200]}"
                print(f"{ticket_id} stopped: {failed[ticket_id]}", flush=True)

    opened = sorted(ticket_ids, key=lambda t: records.lookup_reservation(t).ticket.opened_at)
    usage = Usage()
    async with open_team(create_server(records), model, [usage]) as team:
        for name, work in (("sorted", team.sort), ("finished", team.finish)):
            await asyncio.gather(*(step(name, work, t) for t in opened))
            # Both pick a ticket up where it stopped, so a slow or lost answer gets a second try.
            await asyncio.gather(*(step(name, work, t) for t in list(failed)))
        results = [await _result(team, records, t, failed.get(t, "")) for t in opened]
        return Run(results, team.calls, usage, "".join(stopped[:1]))


async def _result(team: Team, records: BookingRecords, ticket_id: str, error: str) -> Result:
    messages = await team.messages(ticket_id)
    outcome = OUTCOMES.get(records.lookup_reservation(ticket_id).status, "unsolved")
    if outcome == "unsolved" and owner(messages) == Agent.TRIAGE:
        outcome = "support"
    hold = records.holds.get(ticket_id)
    refund = records.refunds.get(ticket_id)
    return Result(
        ticket_id=ticket_id,
        outcome=outcome,
        transfers=transfers(messages),
        listing_id=hold.listing_id if hold else None,
        refund_eur=refund.amount_eur if refund else None,
        calls=[call for call in team.calls if call.ticket_id == ticket_id],
        reply=await team.reply(ticket_id),
        error=error,
    )


def openrouter_model() -> BaseChatModel:
    """The model named in .env, through OpenRouter."""
    load_dotenv(ROOT / ".env", encoding="utf-8-sig")
    if not os.environ.get("OPENROUTER_API_KEY", "").strip():
        sys.exit(
            f"No OPENROUTER_API_KEY in {ROOT / '.env'}. "
            "Copy .env.example to .env and paste your key after the = sign."
        )
    return ChatOpenRouter(
        model=os.environ.get("OPENROUTER_MODEL") or DEFAULT_MODEL,
        max_tokens=8000,
        timeout=120_000,
        app_title="Rescue Agents",
        app_url="https://github.com/nftkingiii/rescue-agents",
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the agent team on the guest tickets.")
    parser.add_argument("tickets", nargs="*", help="last four digits, for a trial. Default: all 60")
    sys.stdout.reconfigure(errors="replace")  # so an old Windows code page can't stop the run
    chosen = [f"LIS-TKT-{number}" for number in parser.parse_args().tickets]
    model = openrouter_model()
    records = load_records()
    unknown = [t for t in chosen if t not in records.ticket_ids]
    if unknown:
        sys.exit(f"No such ticket: {', '.join(unknown)}")

    started = datetime.now(UTC)
    run = asyncio.run(run_tickets(model, records, chosen or records.ticket_ids))
    if run.stopped:
        print(f"\nStopped early. {run.stopped}")
    if not run.usage.calls:
        sys.exit("The model never answered, so there is nothing to save.")
    print(f"\n{run.usage.calls} model calls, USD {run.usage.cost_usd:.4f}")

    if chosen:
        for result in run.results:
            print(f"\n{result.ticket_id}: {result.outcome}\n{result.reply or result.error}")
        return
    # A run that stopped early never replaces the report of one that finished.
    prefix = "unfinished-" if run.stopped else ""
    transcripts = ROOT / "results" / f"{prefix}transcripts.json"
    transcripts.parent.mkdir(exist_ok=True)
    transcripts.write_text(
        json.dumps([asdict(r) for r in run.results], indent=1, ensure_ascii=False, default=str),
        encoding="utf-8",
    )
    saved = transcripts.with_name(f"{prefix}report.md")
    saved.write_text(report(run, records, load_answer_key(), started), encoding="utf-8")
    print(f"Saved results/{saved.name} and results/{transcripts.name}")


if __name__ == "__main__":
    main()
