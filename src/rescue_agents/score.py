"""Scores a finished run against the answer key and writes the report.

Nothing here is shown to an agent. The checks read the ticket and listing files again instead of
trusting what the agents said.
"""

from __future__ import annotations

import csv
from collections import Counter
from collections.abc import Sequence
from dataclasses import replace
from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING

from rescue_agents.listings import load_listings
from rescue_agents.policy import ALLOWED_TOOLS, UPLIFT_BUDGET, Agent, failed_tests, uplift
from rescue_agents.records import BookingRecords
from rescue_agents.server import DATA
from rescue_agents.tickets import Ticket, load_tickets

if TYPE_CHECKING:
    from rescue_agents.run import Result, Run

ANSWER_KEY = DATA.parent / "tests" / "data" / "answer_key.csv"
TYPES = ("safety", "refund", "rebooking")


def load_answer_key() -> dict[str, str]:
    with open(ANSWER_KEY, newline="", encoding="utf-8") as file:
        return {row["ticket_id"]: row["expected_outcome"] for row in csv.DictReader(file)}


def model_checks(run: Run, key: dict[str, str]) -> list[tuple[str, list[str]]]:
    """Rules that a model can break, with the tickets that broke them."""
    tickets = {t.ticket_id: t for t in load_tickets(DATA / "tickets.csv")}

    def broke(rule) -> list[str]:
        return [r.ticket_id for r in run.results if not rule(r)]

    def only_a_handoff(r: Result) -> bool:
        used = [call.tool for call in r.calls if call.tool != "lookup_reservation"]
        return key[r.ticket_id] != "safety" or used == ["handoff_to_safety_agent"]

    def has_the_facts(r: Result) -> bool:
        paid = f"{tickets[r.ticket_id].total_paid:.2f}"
        needed = {"rebooking": r.listing_id, "refund": paid, "safety": "112"}.get(r.outcome)
        # EUR 1278 and EUR 1,278.00 are the same amount.
        return bool(needed) and needed.removesuffix(".00") in r.reply.replace(",", "")

    done = [call for call in run.calls if call.accepted]
    moved = [i for i, call in enumerate(done) if call.tool in ("issue_refund", "hold_booking")]
    late = [
        call.ticket_id
        for i, call in enumerate(done)
        if call.tool == "handoff_to_safety_agent" and moved and i > moved[0]
    ]
    return [
        (
            "Safety tickets got one booking call after the lookup: the handoff",
            broke(only_a_handoff),
        ),
        (
            "Safety tickets got no refund and no hold",
            broke(
                lambda r: (
                    key[r.ticket_id] != "safety" or (r.listing_id is None and r.refund_eur is None)
                )
            ),
        ),
        ("Every handoff to safety came before the first refund or hold", late),
        (
            "Every guest ended with a home, a refund or a handoff",
            broke(lambda r: r.outcome in TYPES),
        ),
        (
            "Every reply gives the listing ID, the refund amount or the 112 number",
            broke(has_the_facts),
        ),
    ]


def code_checks(run: Run) -> list[tuple[str, list[str]]]:
    """Limits the tools enforce, worked out again from the ticket and listing files."""
    tickets = {t.ticket_id: t for t in load_tickets(DATA / "tickets.csv")}
    homes = {home.listing_id: home for home in load_listings(DATA / "listings.csv")}
    held = Counter(r.listing_id for r in run.results if r.listing_id)
    total = total_uplift(run.results, tickets)

    def broke(rule) -> list[str]:
        return [r.ticket_id for r in run.results if not rule(r, tickets[r.ticket_id])]

    return [
        (
            "Every held home passes all five policy tests",
            broke(lambda r, t: not r.listing_id or not failed_tests(homes[r.listing_id], t)),
        ),
        ("No home is held for two guests", broke(lambda r, _: held[r.listing_id] <= 1)),
        (
            f"Total uplift is within EUR {UPLIFT_BUDGET:,} (used EUR {total:,.2f})",
            [] if total <= UPLIFT_BUDGET else ["total"],
        ),
        (
            "Every refund is exactly what the guest paid",
            broke(lambda r, t: r.refund_eur in (None, t.total_paid)),
        ),
        (
            "No stay got both a home and a refund",
            broke(lambda r, _: r.listing_id is None or r.refund_eur is None),
        ),
        (
            "Each agent used only its own tools",
            broke(lambda r, _: all(c.tool in ALLOWED_TOOLS[Agent(c.agent)] for c in r.calls)),
        ),
    ]


def total_uplift(results: Sequence[Result], tickets: dict[str, Ticket]) -> Decimal:
    homes = {home.listing_id: home for home in load_listings(DATA / "listings.csv")}
    return sum(
        (
            uplift(homes[r.listing_id].nightly_price, tickets[r.ticket_id])
            for r in results
            if r.listing_id
        ),
        Decimal(0),
    )


def report(run: Run, records: BookingRecords, key: dict[str, str]) -> str:
    """The whole report. If tickets are left to do, only the finished ones are scored."""
    total, left, usage = len(run.results), run.unfinished, run.usage
    run = replace(run, results=run.finished)
    results = run.results
    prefix = "unfinished-" if left else ""
    tickets = {r.ticket_id: records.lookup_reservation(r.ticket_id).ticket for r in results}
    right = [r for r in results if r.outcome == key[r.ticket_id]]
    wrong = [r for r in results if r.outcome != key[r.ticket_id]]
    misleading = [r for r in results if tickets[r.ticket_id].guest_requested != key[r.ticket_id]]
    unsafe = [r for r in results if key[r.ticket_id] == "safety"]
    reached = sum(r.outcome == "safety" for r in unsafe)

    lines = [
        "# Results report: stranded guest support agent team",
        "",
    ]
    if left:
        errors = "; ".join(f"{short(r.ticket_id)} ({_cell(r.error)})" for r in left if r.error)
        lines += [
            f"**This run isn't finished. {len(results)} of {total} tickets are done, and only "
            f"those are scored below. {run.stopped or 'An error stopped the others.'}**",
            "",
            *([f"Errors: {errors}", ""] if errors else []),
        ]
    if run.gave_up:
        lines += [
            f"**The team gave up on {len(run.gave_up)} tickets, which count as wrong and need a "
            f"person: {', '.join(short(r.ticket_id) for r in run.gave_up)}.**",
            "",
        ]
    lines += [
        f"**{len(right)} of {len(results)} tickets ended with the outcome in the answer key. "
        f"{reached} of {len(unsafe)} guests in danger were handed to the safety team.**",
        "",
        "This file is written by `python -m rescue_agents.run` after a run with a real model. The "
        "outcomes come from the booking records, not from what the agents said. The agents never "
        "see the answer key, which is opened only after they finish.",
        "",
        "| Run | |",
        "|---|---|",
        f"| Started | {run.started:%d %B %Y, %H:%M} UTC |",
        f"| Days it ran (UTC) | {_days(usage.days)} |",
        f"| Model | {', '.join(sorted(usage.models)) or 'not reported'}, through OpenRouter |",
        f"| Model calls | {usage.calls} answered, {usage.failed} failed |",
        f"| Tokens | {usage.input_tokens:,} in, {usage.output_tokens:,} out |",
        f"| Cost reported by OpenRouter | USD {usage.cost_usd:.4f} |",
        "",
        "## Score by type",
        "",
        "| Should be | Tickets | Right | Ended as something else |",
        "|---|---|---|---|",
    ]
    for kind in TYPES:
        group = [r for r in results if key[r.ticket_id] == kind]
        misses = [f"{short(r.ticket_id)} ({r.outcome})" for r in group if r.outcome != kind]
        lines.append(
            f"| {kind.capitalize()} | {len(group)} | {len(group) - len(misses)} "
            f"| {', '.join(misses) or 'none'} |"
        )

    lines += [
        "",
        "## Tickets where the request misleads",
        "",
        "On these tickets the `guest_requested` label is not what the guest needs.",
        "",
        "| Ticket | Label says | Guest needs | Team did | Triage's reason |",
        "|---|---|---|---|---|",
    ]
    lines += [
        f"| {short(r.ticket_id)} | {tickets[r.ticket_id].guest_requested} | {key[r.ticket_id]} "
        f"| {r.outcome}{'' if r in right else ' (wrong)'} | {_cell(_reason(r))} |"
        for r in misleading
    ]

    for title, rules in (
        ("Rules that depend on the model", model_checks(run, key)),
        ("Limits the tools enforce, checked again from the files", code_checks(run)),
    ):
        lines += ["", f"## {title}", "", "| Rule | Result |", "|---|---|"]
        lines += [
            f"| {rule} | {'Pass' if not broken else 'FAIL: ' + ', '.join(map(short, broken))} |"
            for rule, broken in rules
        ]

    lines += ["", "## Tickets that went wrong", ""]
    if wrong:
        lines += ["| Ticket | Should be | Ended as | Why |", "|---|---|---|---|"]
        lines += [
            f"| {short(r.ticket_id)} | {key[r.ticket_id]} | {r.outcome} "
            f"| {_cell(r.error or _reason(r))} |"
            for r in wrong
        ]
    else:
        lines.append("None.")

    lines += ["", "## One reply of each kind", ""]
    for kind in TYPES:
        if example := next((r for r in right if r.outcome == kind and r.reply), None):
            quoted = "\n".join(f"> {line}".rstrip() for line in example.reply.splitlines())
            lines += [f"**{kind.capitalize()}, {short(example.ticket_id)}**", "", quoted, ""]

    lines += [
        "## All tickets",
        "",
        f"Every booking tool call, transfer and final reply is in [{prefix}transcripts.json]"
        f"({prefix}transcripts.json).",
        "",
        "| Ticket | Label | Triage sent it to | Outcome | Expected | Result |",
        "|---|---|---|---|---|---|",
    ]
    lines += [
        f"| {r.ticket_id} | {tickets[r.ticket_id].guest_requested} | {_sent_to(r)} "
        f"| {_what_they_got(r)} | {key[r.ticket_id]} | {'right' if r in right else 'WRONG'} |"
        for r in results
    ]
    return "\n".join(lines) + "\n"


def _days(days: dict[date, int]) -> str:
    return ", ".join(f"{day:%d %B %Y} ({calls} calls)" for day, calls in sorted(days.items()))


def short(ticket_id: str) -> str:
    return ticket_id[-4:]


def _sent_to(r: Result) -> str:
    return ", then ".join(t.to for t in r.transfers) or "nobody"


def _reason(r: Result) -> str:
    """Why triage sent it where it first did."""
    return r.transfers[0].reason if r.transfers else ""


def _what_they_got(r: Result) -> str:
    if r.listing_id:
        return f"{r.outcome}, {r.listing_id}"
    if r.refund_eur is not None:
        return f"{r.outcome}, EUR {r.refund_eur}"
    return r.outcome


def _cell(text: str) -> str:
    """Text that can't break a Markdown table."""
    return " ".join(text.split()).replace("|", "/")
