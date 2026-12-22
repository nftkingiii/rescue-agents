from pathlib import Path

import pytest

from rescue_agents.tickets import Ticket, load_tickets

ROOT = Path(__file__).parent.parent


@pytest.fixture(scope="session")
def tickets() -> dict[str, Ticket]:
    """All 60 tickets, keyed by the last four digits of the ticket ID."""
    return {t.ticket_id[-4:]: t for t in load_tickets(ROOT / "data" / "tickets.csv")}
