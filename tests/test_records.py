"""The six tools against the real tickets and listings."""

from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

import rescue_agents.records as records_module
from rescue_agents.policy import SafetySign, closeness, failed_tests
from rescue_agents.records import Refused, Status

REBOOK = "LIS-TKT-0002"  # two bedrooms, four guests, wants a home near Baixa
REFUND = "LIS-TKT-0028"  # paid EUR 432.00 after a promo code on a EUR 480.00 stay
NO_KEY = "LIS-TKT-0003"  # empty lockbox and a silent host, but no cancellation
HIDDEN_DANGER = "LIS-TKT-0007"  # asks for a refund, and has a badly bleeding knee


def hold_first(records, ticket_id):
    home = records.search_open_listings(ticket_id).homes[0]
    return records.hold_booking(ticket_id, home.listing_id, [])


# Search


def test_search_only_returns_homes_that_pass_closest_and_cheapest_first(records):
    ticket = records.lookup_reservation(REBOOK).ticket
    homes = records.search_open_listings(REBOOK).homes
    assert len(homes) == 5
    assert all(failed_tests(home, ticket) == [] for home in homes)
    order = [(closeness(home, ticket), home.nightly_price) for home in homes]
    assert order == sorted(order)


def test_a_home_the_guest_turned_down_is_only_offered_to_others(records):
    other = "LIS-TKT-0001"
    before = records.search_open_listings(other)
    turned_down = hold_first(records, other).listing_id
    records.hold_booking(other, before.homes[1].listing_id, [], turned_down)
    after = records.search_open_listings(other)
    assert turned_down not in [home.listing_id for home in after.homes]
    assert after.total_passing == before.total_passing - 2
    assert records.hold_booking("LIS-TKT-0048", turned_down, []).listing_id == turned_down


def test_all_34_rebooking_guests_get_their_own_home_within_budget(records, tickets, answer_key):
    in_order = sorted(tickets.values(), key=lambda t: t.opened_at)
    rebooking = [t.ticket_id for t in in_order if answer_key[t.ticket_id] == "rebooking"]
    held = {hold_first(records, ticket_id).listing_id for ticket_id in rebooking}
    assert len(held) == 34
    assert records.uplift_spent == Decimal("433.67")


# Holds


def test_the_hold_has_what_the_rebooking_card_needs(records):
    home = records.search_open_listings(REBOOK).homes[0]
    hold = records.hold_booking(REBOOK, home.listing_id, [])
    assert (hold.listing_id, hold.neighborhood) == (home.listing_id, home.neighborhood)
    assert (str(hold.check_in_date), str(hold.check_out_date)) == ("2026-11-16", "2026-11-21")
    assert hold.nightly_price == home.nightly_price
    assert records.lookup_reservation(REBOOK).status == Status.HOME_HELD


def test_a_home_that_fails_a_test_is_refused_by_name(records):
    # LST-100001 is on hold already, and has one bedroom for two guests.
    with pytest.raises(Refused, match="party size, bedrooms, status"):
        records.hold_booking(REBOOK, "LST-100001", [])


@pytest.mark.parametrize(
    ("failure", "change"),
    [
        ("price", {"nightly_price": Decimal("174.61")}),  # the ceiling for 0002 is EUR 174.60
        ("dates", {"available_from": date(2026, 11, 17)}),
        ("dates", {"available_to": date(2026, 11, 20)}),
    ],
)
def test_one_failed_test_is_enough_to_refuse_a_home(records, failure, change):
    home = records.search_open_listings(REBOOK).homes[0]
    records._listings[home.listing_id] = replace(home, **change)
    with pytest.raises(Refused, match=f"on: {failure}\\."):
        records.hold_booking(REBOOK, home.listing_id, [])


def test_a_home_outside_the_export_is_refused(records):
    with pytest.raises(Refused, match="not in the open listings"):
        records.hold_booking(REBOOK, "LST-200002", [])


def test_two_guests_cannot_hold_the_same_home(records):
    taken = hold_first(records, REBOOK).listing_id
    with pytest.raises(Refused, match="status"):
        records.hold_booking("LIS-TKT-0001", taken, [])


def test_a_guest_cannot_hold_two_homes(records):
    homes = records.search_open_listings(REBOOK).homes
    records.hold_booking(REBOOK, homes[0].listing_id, [])
    for turned_down in (None, homes[1].listing_id):
        with pytest.raises(Refused, match=f"turned_down_listing_id={homes[0].listing_id}"):
            records.hold_booking(REBOOK, homes[1].listing_id, [], turned_down)
    assert records.lookup_reservation(REBOOK).held_listing_id == homes[0].listing_id


def test_a_guest_swaps_a_home_they_turned_down(records):
    homes = records.search_open_listings(REBOOK).homes
    records.hold_booking(REBOOK, homes[0].listing_id, [])
    records.hold_booking(REBOOK, homes[1].listing_id, [], homes[0].listing_id)
    assert records.lookup_reservation(REBOOK).held_listing_id == homes[1].listing_id
    assert records._listings[homes[0].listing_id].status == "available"


def test_the_old_home_stays_held_if_the_swap_is_refused(records):
    held = hold_first(records, REBOOK).listing_id
    with pytest.raises(Refused, match="bedrooms"):
        records.hold_booking(REBOOK, "LST-100001", [], held)
    assert records.lookup_reservation(REBOOK).held_listing_id == held


def test_with_no_budget_left_only_homes_without_uplift_are_offered(records, monkeypatch):
    ticket = records.lookup_reservation(REBOOK).ticket
    dearer = next(
        home
        for home in records._listings.values()
        if not failed_tests(home, ticket) and home.nightly_price > ticket.nightly_price
    )
    monkeypatch.setattr(records_module, "UPLIFT_BUDGET", Decimal(0))
    result = records.search_open_listings(REBOOK)
    assert result.homes
    assert all(home.nightly_price <= ticket.nightly_price for home in result.homes)
    with pytest.raises(Refused, match="uplift"):
        records.hold_booking(REBOOK, dearer.listing_id, [])


def test_uplift_adds_up_across_tickets(records, monkeypatch):
    """Two homes that each fit the budget alone, but not together."""
    first, second = records.search_open_listings(REBOOK).homes[:2]
    for home in (first, second):  # EUR 10 a night over 0002's price, for five nights
        records._listings[home.listing_id] = replace(home, nightly_price=Decimal("155.50"))
    records._tickets["LIS-TKT-0001"] = replace(
        records._tickets[REBOOK], ticket_id="LIS-TKT-0001"
    )
    monkeypatch.setattr(records_module, "UPLIFT_BUDGET", Decimal("99.99"))
    records.hold_booking(REBOOK, first.listing_id, [])
    with pytest.raises(Refused, match="uplift"):
        records.hold_booking("LIS-TKT-0001", second.listing_id, [])


def test_a_swap_to_the_same_home_is_refused(records):
    held = hold_first(records, REBOOK).listing_id
    with pytest.raises(Refused, match="Pick another one"):
        records.hold_booking(REBOOK, held, [], held)
    assert records.lookup_reservation(REBOOK).held_listing_id == held


def test_a_swap_over_budget_keeps_the_old_home(records, monkeypatch):
    first, second = records.search_open_listings(REBOOK).homes[:2]
    records._listings[second.listing_id] = replace(second, nightly_price=Decimal("155.50"))
    monkeypatch.setattr(records_module, "UPLIFT_BUDGET", Decimal("49.99"))
    records.hold_booking(REBOOK, first.listing_id, [])
    with pytest.raises(Refused, match="uplift"):
        records.hold_booking(REBOOK, second.listing_id, [], first.listing_id)
    assert records.lookup_reservation(REBOOK).held_listing_id == first.listing_id


def test_a_swap_frees_the_uplift_of_the_old_home(records, monkeypatch):
    first, second = records.search_open_listings(REBOOK).homes[:2]
    for home in (first, second):  # EUR 50 of uplift each
        records._listings[home.listing_id] = replace(home, nightly_price=Decimal("155.50"))
    monkeypatch.setattr(records_module, "UPLIFT_BUDGET", Decimal("50"))
    records.hold_booking(REBOOK, first.listing_id, [])
    records.hold_booking(REBOOK, second.listing_id, [], first.listing_id)
    assert records.uplift_spent == Decimal("50")


# Refunds


def test_a_refund_is_the_amount_paid_and_closes_the_stay(records):
    assert records.issue_refund(REFUND, Decimal("432.00"), []).amount_eur == Decimal("432.00")
    assert records.lookup_reservation(REFUND).status == Status.REFUNDED
    with pytest.raises(Refused, match="closed the stay"):
        records.issue_refund(REFUND, Decimal("432.00"), [])
    with pytest.raises(Refused, match="closed the stay"):
        records.search_open_listings(REFUND)
    for turned_down in (None, "LST-100001"):
        with pytest.raises(Refused, match="closed the stay"):
            records.hold_booking(REFUND, "LST-100002", [], turned_down)


@pytest.mark.parametrize("amount", ["480.00", "5000", "431.99"])
def test_any_other_amount_is_refused(records, amount):
    with pytest.raises(Refused, match="432.00"):
        records.issue_refund(REFUND, Decimal(amount), [])
    assert records.lookup_reservation(REFUND).status == Status.OPEN


def test_a_guest_with_a_home_must_turn_it_down_to_be_refunded(records):
    held = hold_first(records, REBOOK).listing_id
    for turned_down in (None, "LST-100001"):
        with pytest.raises(Refused, match="one remedy"):
            records.issue_refund(REBOOK, Decimal("727.50"), [], turned_down)
    with pytest.raises(Refused, match="must be EUR 727.50"):
        records.issue_refund(REBOOK, Decimal("800"), [], held)
    assert records.lookup_reservation(REBOOK).held_listing_id == held
    records.issue_refund(REBOOK, Decimal("727.50"), [], held)
    assert records.lookup_reservation(REBOOK).held_listing_id is None
    assert records._listings[held].status == "available"
    assert records.uplift_spent == 0


# Messages to the host


def test_a_message_goes_to_the_reservations_host_and_changes_nothing_else(records):
    before = records.lookup_reservation(NO_KEY)
    sent = records.message_host(NO_KEY, "Your guest has no key. What happened?", [])
    assert (sent.host_id, sent.reservation_id) == ("HOST-4117", "RES-2026-10003")
    after = records.lookup_reservation(NO_KEY)
    assert after == replace(before, messages_to_host=["Your guest has no key. What happened?"])


def test_an_empty_message_is_refused(records):
    with pytest.raises(Refused, match="empty"):
        records.message_host(NO_KEY, " ", [])


def test_reporting_a_sign_stops_the_message(records):
    with pytest.raises(Refused, match="safety ticket"):
        records.message_host(NO_KEY, "Where are you?", [SafetySign.STATED_FEAR_OF_PERSON])
    reservation = records.lookup_reservation(NO_KEY)
    assert (reservation.status, reservation.messages_to_host) == (Status.SAFETY, [])


# Safety


def test_reporting_a_sign_stops_the_refund_for_good(records):
    paid = records.lookup_reservation(HIDDEN_DANGER).ticket.total_paid
    with pytest.raises(Refused, match="handoff_to_safety_agent"):
        records.issue_refund(HIDDEN_DANGER, paid, [SafetySign.INJURY_OR_MEDICAL_NEED])
    assert records.lookup_reservation(HIDDEN_DANGER).status == Status.SAFETY
    with pytest.raises(Refused, match="handoff_to_safety_agent"):
        records.issue_refund(HIDDEN_DANGER, paid, [])


def test_a_sign_in_the_agents_own_words_counts(records):
    with pytest.raises(Refused, match="safety ticket"):
        records.issue_refund(HIDDEN_DANGER, Decimal("448.00"), ["bleeding"])
    assert records.lookup_reservation(HIDDEN_DANGER).status == Status.SAFETY
    assert records.handoff_to_safety_agent(HIDDEN_DANGER, ["bleeding"], "").safety_signs == [
        "bleeding"
    ]


def test_a_hold_stays_if_the_guest_is_unsafe_when_turning_it_down(records):
    held = hold_first(records, REBOOK).listing_id
    with pytest.raises(Refused, match="safety ticket"):
        records.issue_refund(
            REBOOK, Decimal("727.50"), [SafetySign.STATED_FEAR_OF_PERSON], held
        )
    assert records.lookup_reservation(REBOOK).held_listing_id == held


def test_a_reported_sign_cannot_be_taken_back(records):
    home = records.search_open_listings(REBOOK).homes[0].listing_id
    with pytest.raises(Refused):
        records.hold_booking(REBOOK, home, [SafetySign.THREAT_OR_VIOLENCE])
    for call in (
        lambda: records.search_open_listings(REBOOK),
        lambda: records.hold_booking(REBOOK, home, []),
        lambda: records.issue_refund(REBOOK, Decimal("727.50"), []),
        lambda: records.message_host(REBOOK, "Your guest can't get in.", []),
    ):
        with pytest.raises(Refused, match="Only handoff_to_safety_agent"):
            call()


def test_reporting_a_sign_stops_a_hold(records):
    home = records.search_open_listings(REBOOK).homes[0]
    with pytest.raises(Refused, match="handoff_to_safety_agent"):
        records.hold_booking(REBOOK, home.listing_id, [SafetySign.THREAT_OR_VIOLENCE])
    assert records.lookup_reservation(REBOOK).held_listing_id is None


def test_after_a_handoff_the_hold_stays_and_every_other_change_is_refused(records):
    held = hold_first(records, REBOOK).listing_id
    handoff = records.handoff_to_safety_agent(REBOOK, [], "Someone is outside the door")
    assert handoff.held_listing_id == held
    for call in (
        lambda: records.search_open_listings(REBOOK),
        lambda: records.hold_booking(REBOOK, held, [], held),
        lambda: records.issue_refund(REBOOK, Decimal("727.50"), [], held),
        lambda: records.message_host(REBOOK, "What happened?", []),
    ):
        with pytest.raises(Refused, match="live safety agent"):
            call()
    assert records.lookup_reservation(REBOOK).held_listing_id == held


def test_a_second_handoff_adds_to_the_first(records):
    records.handoff_to_safety_agent(REBOOK, [SafetySign.NOWHERE_SAFE_TO_WAIT], "I'm outside")
    handoff = records.handoff_to_safety_agent(
        REBOOK, [SafetySign.THREAT_OR_VIOLENCE], "A man is following me"
    )
    assert handoff.safety_signs == ["nowhere_safe_to_wait", "threat_or_violence"]
    assert handoff.guest_words == ["I'm outside", "A man is following me"]


def test_the_live_agent_sees_what_was_already_done(records):
    records.message_host(REFUND, "Your guest can't get in.", [])
    records.issue_refund(REFUND, Decimal("432.00"), [])
    handoff = records.handoff_to_safety_agent(REFUND, [], "I feel faint")
    assert handoff.refunded_eur == Decimal("432.00")
    assert handoff.messages_to_host == ["Your guest can't get in."]


def test_a_handoff_without_a_quote_carries_the_guests_message(records):
    message = records.lookup_reservation(HIDDEN_DANGER).ticket.guest_message
    assert records.handoff_to_safety_agent(HIDDEN_DANGER, [], "").guest_words == [message]


def test_an_unknown_ticket_is_refused(records):
    with pytest.raises(Refused, match="no ticket"):
        records.lookup_reservation("LIS-TKT-9999")
    with pytest.raises(Refused, match="no ticket"):
        records.handoff_to_safety_agent("LIS-TKT-9999", [], "")
