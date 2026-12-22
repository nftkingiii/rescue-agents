"""Checks the table in ticket-sorting.md against the answer key."""

import csv
from collections import Counter
from decimal import Decimal
from pathlib import Path

import pytest

from rescue_agents.policy import (
    PRICE_CEILING,
    UPLIFT_BUDGET,
    SafetySign,
    TicketType,
    choose_type,
    uplift,
)

ROOT = Path(__file__).parent.parent
TABLE = ROOT / "specs" / "001-ticket-handling-rules" / "ticket-sorting.md"


@pytest.fixture(scope="module")
def sorting() -> dict[str, dict[str, str]]:
    rows = {}
    for line in TABLE.read_text(encoding="utf-8").splitlines():
        if line.startswith("| LIS-TKT-"):
            ticket_id, label, kind, signs, _why = [c.strip() for c in line.strip("|").split("|")]
            rows[ticket_id] = {"label": label, "type": kind, "signs": signs}
    return rows


@pytest.fixture(scope="module")
def answer_key() -> dict[str, str]:
    with open(ROOT / "tests" / "data" / "answer_key.csv", newline="") as file:
        return {row["ticket_id"]: row["expected_outcome"] for row in csv.DictReader(file)}


def test_every_ticket_matches_the_answer_key(sorting, answer_key):
    assert {ticket_id: row["type"] for ticket_id, row in sorting.items()} == answer_key
    assert Counter(answer_key.values()) == {"rebooking": 34, "refund": 20, "safety": 6}


def test_labels_match_the_ticket_file(sorting, tickets):
    assert {k: row["label"] for k, row in sorting.items()} == {
        t.ticket_id: t.guest_requested for t in tickets.values()
    }


def test_exactly_the_tickets_with_a_sign_are_safety(sorting):
    for row in sorting.values():
        signs = [] if row["signs"] == "none" else [SafetySign(s) for s in row["signs"].split(", ")]
        kind = choose_type(signs, unsure_about_safety=False, declines_rebooking=False)
        assert (row["type"] == TicketType.SAFETY) == (kind == TicketType.SAFETY)


def test_uplift_stays_in_budget_even_at_the_price_ceiling(sorting, tickets):
    def worst_case(*types):
        return sum(
            uplift(t.nightly_price * PRICE_CEILING, t)
            for t in tickets.values()
            if sorting[t.ticket_id]["type"] in types
        )

    assert worst_case(TicketType.REBOOKING) == Decimal("6327.30")
    assert worst_case(TicketType.REBOOKING, TicketType.SAFETY) == Decimal("6937.30")
    assert Decimal("6937.30") < UPLIFT_BUDGET
