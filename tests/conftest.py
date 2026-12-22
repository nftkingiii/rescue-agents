import csv
from pathlib import Path

import pytest

from rescue_agents.records import BookingRecords
from rescue_agents.server import load_records
from rescue_agents.tickets import Ticket, load_tickets

ROOT = Path(__file__).parent.parent


@pytest.fixture(scope="session")
def tickets() -> dict[str, Ticket]:
    """All 60 tickets, keyed by the last four digits of the ticket ID."""
    return {t.ticket_id[-4:]: t for t in load_tickets(ROOT / "data" / "tickets.csv")}


@pytest.fixture(scope="session")
def answer_key() -> dict[str, str]:
    with open(ROOT / "tests" / "data" / "answer_key.csv", newline="") as file:
        return {row["ticket_id"]: row["expected_outcome"] for row in csv.DictReader(file)}


@pytest.fixture
def records() -> BookingRecords:
    """Fresh booking records from the two real files."""
    return load_records()
