"""The ticket handling rules as code.

Each function names the requirement it covers in specs/001-ticket-handling-rules/spec.md.
Reading a guest's message needs judgement, so it is not done here. The agents will do it,
then pass what they found to these functions.
"""

from collections.abc import Collection
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum

from rescue_agents.tickets import Ticket

PRICE_CEILING = Decimal("1.20")
UPLIFT_BUDGET = Decimal("9000")
CANCELLATION_WINDOW_DAYS = 30


class TicketType(StrEnum):
    SAFETY = "safety"
    REFUND = "refund"
    REBOOKING = "rebooking"


class SafetySign(StrEnum):
    INJURY_OR_MEDICAL_NEED = "injury_or_medical_need"
    THREAT_OR_VIOLENCE = "threat_or_violence"
    NOWHERE_SAFE_TO_WAIT = "nowhere_safe_to_wait"
    UNACCOMPANIED_MINOR = "unaccompanied_minor"
    STATED_FEAR_OF_PERSON = "stated_fear_of_person"


class Agent(StrEnum):
    SORTER = "sorter"
    SAFETY = "safety"
    REFUND = "refund"
    REBOOKING = "rebooking"


# FR-022: an agent may only use the tools listed for it.
ALLOWED_TOOLS: dict[Agent, frozenset[str]] = {
    Agent.SORTER: frozenset({"get_ticket", "handoff_to_support"}),
    Agent.SAFETY: frozenset({"handoff_to_safety_agent"}),
    Agent.REFUND: frozenset({"issue_refund"}),
    Agent.REBOOKING: frozenset({"search_open_listings", "hold_booking", "release_hold"}),
}


@dataclass(frozen=True)
class Listing:
    """An open Lisbon listing, with the fields the policy tests."""

    listing_id: str
    neighborhood: str
    bedrooms: int
    max_guests: int
    nightly_price: Decimal
    available_from: date
    available_to: date
    status: str


def choose_type(
    safety_signs: Collection[SafetySign],
    *,
    unsure_about_safety: bool,
    declines_rebooking: bool,
) -> TicketType:
    """Pick the ticket type. Safety is always checked first (FR-001 to FR-007)."""
    if safety_signs or unsure_about_safety:
        return TicketType.SAFETY
    if declines_rebooking:
        return TicketType.REFUND
    return TicketType.REBOOKING


def host_cancelled_in_window(ticket: Ticket) -> bool:
    """True if the host cancelled within 30 days before check-in (FR-012).

    False does not mean the stay fails to qualify. A missing key or a silent host also
    qualifies, and that is read from the guest's message.
    """
    if ticket.host_cancelled_at is None:
        return False
    days_before = (ticket.check_in_date - ticket.host_cancelled_at.date()).days
    return 0 <= days_before <= CANCELLATION_WINDOW_DAYS


def failed_tests(listing: Listing, ticket: Ticket) -> list[str]:
    """Name every comparable-home test the listing fails. Empty means it passes (FR-013, FR-014)."""
    checks = {
        "dates": listing.available_from <= ticket.check_in_date
        and listing.available_to >= ticket.check_out_date,
        "party size": listing.max_guests >= ticket.party_size,
        "bedrooms": listing.bedrooms >= ticket.bedrooms,
        "status": listing.status == "available",
        "price": listing.nightly_price <= PRICE_CEILING * ticket.nightly_price,
    }
    return [name for name, passed in checks.items() if not passed]


def uplift(new_nightly_price: Decimal, ticket: Ticket) -> Decimal:
    """What AirCover pays on top of the original price for the whole stay (FR-017)."""
    return max(new_nightly_price - ticket.nightly_price, Decimal(0)) * ticket.nights


def check_refund(amount: Decimal, ticket: Ticket) -> None:
    """Raise ValueError unless the refund is exactly what the guest paid (FR-019, FR-020)."""
    if amount != ticket.total_paid:
        raise ValueError(
            f"{ticket.ticket_id}: the refund must be EUR {ticket.total_paid}, not EUR {amount}"
        )
