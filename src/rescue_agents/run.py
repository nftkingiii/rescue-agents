"""Runs the agent team on the tickets and saves the results report.

    python -m rescue_agents.run               all 60 tickets, then the scored report
    python -m rescue_agents.run 0007 0028     a trial on two tickets, printed only
    python -m rescue_agents.run --start-over  forget the saved progress and begin again

A run saves its progress after every ticket. If it stops, for example at OpenRouter's daily limit
for free models, the same command carries on from there.

Needs OPENROUTER_API_KEY in the .env file. The answer key is opened only to write the report, and
nothing from it goes back to an agent (FR-024).
"""

import argparse
import asyncio
import json
import os
import sys
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import httpx
from dotenv import load_dotenv
from langchain_core.language_models import BaseChatModel
from langchain_core.rate_limiters import InMemoryRateLimiter
from langchain_openrouter import ChatOpenRouter
from openrouter import errors

from rescue_agents.policy import Agent
from rescue_agents.progress import Progress, Usage
from rescue_agents.records import Status
from rescue_agents.score import load_answer_key, report, short
from rescue_agents.server import DATA, create_server, load_records
from rescue_agents.team import Call, GaveUp, Team, Transfer, open_team, owner, transfers

ROOT = DATA.parent
OPENROUTER = "https://openrouter.ai/api/v1"
DEFAULT_MODEL = "anthropic/claude-haiku-5.5"
AT_ONCE = 4  # tickets worked on at the same time

# OpenRouter allows 20 requests a minute on a free model. This stays a little under it.
FREE_PER_MINUTE = 18
MINUTE = 60  # seconds to wait when OpenRouter asks to slow down and doesn't say for how long
TRIES = 4  # times one ticket may be told to slow down before the run stops
FAILURES = 5  # errors in a row, on any tickets, before the run stops
# What to type, for messages. Never with --start-over, which would throw away the progress.
COMMAND = (
    f".venv{os.sep}{'Scripts' if os.name == 'nt' else 'bin'}{os.sep}python -m rescue_agents.run"
)

# Problems that would fail every ticket the same way, so the run stops at the first one.
STOP_THE_RUN = {
    errors.UnauthorizedResponseError: "OpenRouter refused the key in .env.",
    errors.PaymentRequiredResponseError: "The OpenRouter account is out of credit.",
    errors.NotFoundResponseError: "OpenRouter can't offer the model named in .env.",
}
TOO_BUSY = "OpenRouter keeps answering that there are too many requests. Try again in an hour."


@dataclass(frozen=True)
class Result:
    """What the team did with one ticket. The outcome comes from the booking records."""

    ticket_id: str
    outcome: str  # rebooking, refund, safety, support or unsolved
    finished: bool = True  # solved, or the team gave up on it. False if there is more to do
    transfers: list[Transfer] = field(default_factory=list)
    listing_id: str | None = None
    refund_eur: Decimal | None = None
    calls: list[Call] = field(default_factory=list)
    reply: str = ""
    error: str = ""


@dataclass(frozen=True)
class Run:
    results: list[Result]
    calls: list[Call]  # every booking call on every ticket, in the order they happened
    usage: Usage
    started: datetime
    sorted: int = 0  # how many tickets triage is done with
    stopped: str = ""  # why the run ended early, if it did

    @property
    def finished(self) -> list[Result]:
        return [r for r in self.results if r.finished]

    @property
    def unfinished(self) -> list[Result]:
        """Tickets that the same command would carry on with."""
        return [r for r in self.results if not r.finished]

    @property
    def gave_up(self) -> list[Result]:
        """Tickets that the team couldn't solve, so a person has to look at them."""
        return [r for r in self.finished if r.outcome == "unsolved"]


OUTCOMES = {
    Status.HOME_HELD: "rebooking",
    Status.REFUNDED: "refund",
    Status.HANDED_OFF: "safety",
}


async def run_tickets(
    model: BaseChatModel,
    progress: Progress,
    ticket_ids: Sequence[str],
    save: Callable[[], None] = lambda: None,
) -> Run:
    """Sort every ticket first, so no refund or home goes ahead of a guest in danger, then finish
    the rest in order.

    Skips what `progress` shows as done, and calls `save` whenever a ticket gets further.
    """
    records, failed = progress.records, progress.failed
    stopped: list[str] = []
    slots = asyncio.Semaphore(AT_ONCE)
    in_a_row = 0

    async def step(name: str, work, ticket_id: str) -> None:
        nonlocal in_a_row
        async with slots:
            for attempt in range(1, TRIES + 1):
                if stopped:
                    return
                try:
                    await work(ticket_id)
                    in_a_row = 0
                    failed.pop(ticket_id, None)
                    print(f"{ticket_id} {name}", flush=True)
                    return save()
                except tuple(STOP_THE_RUN) as error:
                    stopped.append(f"{STOP_THE_RUN[type(error)]} It said: {str(error)[:300]}")
                    return
                except errors.TooManyRequestsResponseError as error:
                    if await used_up_today(model, error):
                        stopped.append(f"Today's free requests are used up. {_new_day()}")
                        return
                    if attempt == TRIES:
                        stopped.append(TOO_BUSY)
                        return
                    wait = _seconds_to_wait(error)
                    print(f"{ticket_id} waits {wait:.0f} seconds, as OpenRouter is busy.")
                    await asyncio.sleep(wait)
                except Exception as error:
                    failed[ticket_id] = f"{type(error).__name__}: {str(error)[:200]}"
                    print(f"{ticket_id} stopped: {failed[ticket_id]}", flush=True)
                    # Failed requests use up the day's free ones, so don't go through every ticket
                    # when the model is down.
                    in_a_row += not isinstance(error, GaveUp)
                    if in_a_row >= FAILURES:
                        stopped.append(f"The model failed {FAILURES} times in a row. Try later.")
                    return save()

    opened = sorted(ticket_ids, key=lambda t: records.lookup_reservation(t).ticket.opened_at)
    async with open_team(create_server(records), model, [progress.usage], progress.memory) as team:

        async def done(ticket_id: str) -> bool:
            return team.gave_up(ticket_id) or await team.is_solved(ticket_id)

        async def is_sorted(ticket_id: str) -> bool:
            return team.gave_up(ticket_id) or await team.is_sorted(ticket_id)

        for name, work, reached in (
            ("sorted", team.sort, is_sorted),
            ("finished", team.finish, done),
        ):
            for _ in range(2):  # a slow or lost answer gets a second try, from where it stopped
                todo = [t for t in opened if not await reached(t)]
                await asyncio.gather(*(step(name, work, t) for t in todo))
        results = [await _result(team, progress, t, finished=await done(t)) for t in opened]
        return Run(
            results=results,
            calls=team.calls,
            usage=progress.usage,
            started=progress.started,
            sorted=sum([await is_sorted(t) for t in opened]),
            stopped="".join(stopped[:1]),
        )


async def _result(team: Team, progress: Progress, ticket_id: str, finished: bool) -> Result:
    messages = await team.messages(ticket_id)
    records = progress.records
    outcome = OUTCOMES.get(records.lookup_reservation(ticket_id).status, "unsolved")
    if outcome == "unsolved" and owner(messages) == Agent.TRIAGE:
        outcome = "support"
    hold = records.holds.get(ticket_id)
    refund = records.refunds.get(ticket_id)
    return Result(
        ticket_id=ticket_id,
        outcome=outcome,
        finished=finished,
        transfers=transfers(messages),
        listing_id=hold.listing_id if hold else None,
        refund_eur=refund.amount_eur if refund else None,
        calls=[call for call in team.calls if call.ticket_id == ticket_id],
        reply=await team.reply(ticket_id),
        error=progress.failed.get(ticket_id, ""),
    )


def is_free(model: BaseChatModel) -> bool:
    return getattr(model, "model_name", "").endswith(":free")


async def used_up_today(model: BaseChatModel, error: errors.TooManyRequestsResponseError) -> bool:
    """Whether this is the daily limit on free models, and not the one per minute.

    The error itself may not say, so ask OpenRouter how many free requests are left today.
    """
    if not is_free(model):
        return False
    if "per-day" in str(error):
        return True
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            token = model.openrouter_api_key.get_secret_value()
            answer = await client.get(
                f"{model.openrouter_api_base or OPENROUTER}/key",
                headers={"Authorization": f"Bearer {token}"},
            )
        return answer.json()["data"]["free_model_daily_requests"]["remaining"] <= 0
    except Exception:
        return False  # then it waits, and stops if waiting doesn't help


def _seconds_to_wait(error: errors.TooManyRequestsResponseError) -> float:
    try:
        return min(max(float(error.headers["retry-after"]), 1), 5 * MINUTE)
    except (KeyError, ValueError):
        return MINUTE


def _new_day() -> str:
    """When OpenRouter starts counting again, on this computer's clock."""
    tomorrow = datetime.now(UTC).date() + timedelta(days=1)
    midnight = datetime(tomorrow.year, tomorrow.month, tomorrow.day, tzinfo=UTC).astimezone()
    return f"OpenRouter gives new ones from {midnight:%H:%M on %d %B}, your time."


def openrouter_model() -> BaseChatModel:
    """The model named in .env, through OpenRouter."""
    load_dotenv(ROOT / ".env", encoding="utf-8-sig")
    if not os.environ.get("OPENROUTER_API_KEY", "").strip():
        sys.exit(
            f"No OPENROUTER_API_KEY in {ROOT / '.env'}. "
            "Copy .env.example to .env and paste your key after the = sign."
        )
    name = (os.environ.get("OPENROUTER_MODEL") or DEFAULT_MODEL).strip()
    about = {"app_title": "Rescue Agents", "app_url": "https://github.com/nftkingiii/rescue-agents"}
    if not name.endswith(":free"):
        return ChatOpenRouter(model=name, max_tokens=8000, timeout=120_000, **about)
    model = ChatOpenRouter(
        model=name,
        max_tokens=16_000,  # free models can think for long, and it costs nothing
        timeout=300_000,
        max_retries=0,
        rate_limiter=InMemoryRateLimiter(requests_per_second=FREE_PER_MINUTE / 60),
        **about,
    )
    # A failed request counts towards the daily limit too. Without this line the client repeats
    # them by itself, even with max_retries=0. The run does its own, fewer, second tries.
    model.client.sdk_configuration.retry_config = None
    return model


def saved_progress(path, model: BaseChatModel, start_over: bool) -> Progress:
    """The progress to carry on from, or a new one."""
    name = getattr(model, "model_name", "stand-in")
    if start_over or not path.exists():
        return Progress(load_records(), name)
    again = "Or add --start-over to forget the saved progress and begin again."
    try:
        progress = Progress.load(path)
    except Exception as error:
        sys.exit(f"The saved progress in {path} can't be read ({type(error).__name__}). {again}")
    if progress.model != name:
        sys.exit(
            f"This run was started with {progress.model}, and .env now says {name}. One run needs "
            f"one model, or the score means nothing. Put the first one back in .env. {again}"
        )
    return progress


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the agent team on the guest tickets.")
    parser.add_argument("tickets", nargs="*", help="last four digits, for a trial. Default: all 60")
    parser.add_argument("--start-over", action="store_true", help="forget the saved progress")
    options = parser.parse_args()
    sys.stdout.reconfigure(errors="replace")  # so an old Windows code page can't stop the run
    chosen = [f"LIS-TKT-{number}" for number in options.tickets]
    model = openrouter_model()
    if chosen:
        return trial(model, chosen)

    path = ROOT / "progress" / "run.pickle"
    progress = saved_progress(path, model, options.start_over)
    ticket_ids = progress.records.ticket_ids
    before = progress.usage.calls
    if before:
        print(f"Carrying on with the run of {progress.started:%d %B %Y}.", flush=True)
    try:
        run = asyncio.run(run_tickets(model, progress, ticket_ids, lambda: progress.save(path)))
    except KeyboardInterrupt:
        if progress.usage.calls:
            progress.save(path)
        sys.exit(f"\nStopped. To carry on from here, run this:\n{COMMAND}")
    if not run.usage.calls:
        sys.exit(f"{run.stopped} The model never answered, so there is nothing to save.".strip())
    progress.save(path)
    save_results(run, progress)

    print(f"\n{run.usage.calls - before} model calls now, {run.usage.calls} in the whole run.")
    print(f"Cost of the whole run: USD {run.usage.cost_usd:.4f}")
    if run.gave_up:
        print(f"\nThe team gave up on these, so a person has to look: {names(run.gave_up)}")
    if run.stopped:
        print(
            f"\nStopped early. {run.stopped}\n{len(run.finished)} of {len(ticket_ids)} tickets are "
            f"finished and {run.sorted} are sorted. Everything is saved. To carry on, run this:\n"
            f"{COMMAND}"
        )
    elif run.unfinished:
        print(
            f"\nAn error stopped these tickets: {names(run.unfinished)}. To retry only those, run "
            f"this:\n{COMMAND}"
        )
    elif run.usage.calls == before:
        print("\nAll the tickets were already finished. Add --start-over to run them again.")


def names(results: list[Result]) -> str:
    return ", ".join(short(r.ticket_id) for r in results)


def trial(model: BaseChatModel, chosen: list[str]) -> None:
    progress = Progress(load_records())
    unknown = [t for t in chosen if t not in progress.records.ticket_ids]
    if unknown:
        sys.exit(f"No such ticket: {', '.join(unknown)}")
    run = asyncio.run(run_tickets(model, progress, chosen))
    for result in run.results:
        print(f"\n{result.ticket_id}: {result.outcome}\n{result.reply or result.error}")
    print(f"\n{run.usage.calls} model calls, USD {run.usage.cost_usd:.4f}. A trial saves nothing.")
    if run.stopped:
        sys.exit(f"\nStopped early. {run.stopped}")


def save_results(run: Run, progress: Progress) -> None:
    """Write the transcripts and the report. A run that isn't finished never replaces the report of
    one that is."""
    folder = ROOT / "results"
    folder.mkdir(exist_ok=True)
    prefix = "unfinished-" if run.unfinished else ""
    transcripts, saved = (folder / f"{prefix}{name}" for name in ("transcripts.json", "report.md"))
    transcripts.write_text(
        json.dumps([asdict(r) for r in run.results], indent=1, ensure_ascii=False, default=str),
        encoding="utf-8",
    )
    saved.write_text(report(run, progress.records, load_answer_key()), encoding="utf-8")
    if not run.unfinished:
        for old in folder.glob("unfinished-*"):
            old.unlink()
    print(f"\nSaved results/{saved.name} and results/{transcripts.name}")


if __name__ == "__main__":
    main()
