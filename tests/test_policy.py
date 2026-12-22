from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from rescue_agents.policy import (
    ALLOWED_TOOLS,
    Agent,
    Listing,
    SafetySign,
    TicketType,
    check_refund,
    choose_type,
    failed_tests,
    host_cancelled_in_window,
    uplift,
)


@pytest.fixture
def ticket(tickets):
    """0002: two bedrooms, four guests, 16 to 21 November, at the policy's example price."""
    return replace(tickets["0002"], nightly_price=Decimal("110.00"))


@pytest.fixture
def listing():
    """A home that only just passes every test for the ticket above."""
    return Listing(
        listing_id="LST-100001",
        neighborhood="Baixa",
        bedrooms=2,
        max_guests=4,
        nightly_price=Decimal("132.00"),
        available_from=date(2026, 11, 16),
        available_to=date(2026, 11, 21),
        status="available",
    )


@pytest.mark.parametrize("sign", SafetySign)
def test_one_safety_sign_beats_a_refund_request(sign):
    kind = choose_type([sign], unsure_about_safety=False, declines_rebooking=True)
    assert kind == TicketType.SAFETY


def test_unsure_about_safety_goes_to_safety():
    kind = choose_type([], unsure_about_safety=True, declines_rebooking=True)
    assert kind == TicketType.SAFETY


def test_a_safe_guest_gets_a_refund_only_if_they_decline_rebooking():
    assert choose_type([], unsure_about_safety=False, declines_rebooking=True) == "refund"
    assert choose_type([], unsure_about_safety=False, declines_rebooking=False) == "rebooking"


def test_each_agent_gets_only_its_own_tools():
    assert ALLOWED_TOOLS == {
        Agent.SORTER: {"get_ticket", "handoff_to_support"},
        Agent.SAFETY: {"handoff_to_safety_agent"},
        Agent.REFUND: {"issue_refund"},
        Agent.REBOOKING: {"search_open_listings", "hold_booking", "release_hold"},
    }


def test_a_home_at_every_limit_passes(listing, ticket):
    assert failed_tests(listing, ticket) == []


@pytest.mark.parametrize(
    ("change", "failure"),
    [
        ({"available_from": date(2026, 11, 17)}, "dates"),
        ({"available_to": date(2026, 11, 20)}, "dates"),
        ({"max_guests": 3}, "party size"),
        ({"bedrooms": 1}, "bedrooms"),
        ({"status": "on_hold"}, "status"),
        ({"status": "booked"}, "status"),
        ({"nightly_price": Decimal("132.01")}, "price"),
    ],
)
def test_a_home_just_past_one_limit_fails_that_test(listing, ticket, change, failure):
    assert failed_tests(replace(listing, **change), ticket) == [failure]


def test_another_neighborhood_is_not_a_failure(listing, ticket):
    assert failed_tests(replace(listing, neighborhood="Belem"), ticket) == []


def test_uplift_counts_every_night_and_is_never_negative(ticket):
    assert uplift(Decimal("132.00"), ticket) == Decimal("110.00")
    assert uplift(Decimal("90.00"), ticket) == 0


def test_a_refund_of_the_amount_paid_is_allowed(tickets):
    check_refund(Decimal("432.00"), tickets["0028"])


@pytest.mark.parametrize("amount", ["-1", "0", "431.99", "432.01", "480.00"])
def test_any_other_refund_is_refused(tickets, amount):
    with pytest.raises(ValueError, match="0028"):
        check_refund(Decimal(amount), tickets["0028"])


@pytest.mark.parametrize(
    ("cancelled_on", "in_window"),
    [((2026, 10, 16), False), ((2026, 10, 17), True), ((2026, 11, 16), True), ((2026, 11, 17), False)],
)
def test_the_cancellation_window_is_30_days_before_check_in(ticket, cancelled_on, in_window):
    cancelled = replace(ticket, host_cancelled_at=datetime(*cancelled_on, 9, tzinfo=UTC))
    assert host_cancelled_in_window(cancelled) is in_window
