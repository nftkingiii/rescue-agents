"""The FastMCP server for the booking tools. Start it with: python -m rescue_agents.server

It runs over HTTP as one process, so every agent works on the same holds and refunds. They
are kept in memory, and a restart goes back to the two files as they were exported.
"""

from pathlib import Path

from fastmcp import FastMCP

from rescue_agents.listings import load_listings
from rescue_agents.records import BookingRecords
from rescue_agents.tickets import load_tickets

DATA = Path(__file__).parents[2] / "data"


def load_records() -> BookingRecords:
    return BookingRecords(
        load_tickets(DATA / "tickets.csv"), load_listings(DATA / "listings.csv")
    )


def create_server(records: BookingRecords) -> FastMCP:
    server = FastMCP("Lisbon booking tools")
    for tool in (
        records.lookup_reservation,
        records.search_open_listings,
        records.hold_booking,
        records.issue_refund,
        records.message_host,
        records.handoff_to_safety_agent,
    ):
        # One call at a time, so two agents can't hold the same home at the same moment.
        server.tool(tool, run_in_thread=False)
    return server


if __name__ == "__main__":
    create_server(load_records()).run(transport="http")
