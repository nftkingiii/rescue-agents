from decimal import Decimal

import pytest

from rescue_agents.policy import host_cancelled_in_window
from rescue_agents.tickets import load_tickets


def test_all_60_tickets_load(tickets):
    assert len(tickets) == 60


def test_a_file_with_the_answer_key_is_refused(tmp_path):
    path = tmp_path / "tickets.csv"
    path.write_text("ticket_id,expected_outcome\nLIS-TKT-0001,rebooking\n")
    with pytest.raises(ValueError, match="answer key"):
        load_tickets(path)


def test_only_0028_paid_less_than_the_listed_price(tickets):
    different = [k for k, t in tickets.items() if t.total_paid != t.nights * t.nightly_price]
    assert different == ["0028"]
    assert tickets["0028"].total_paid == Decimal("432.00")


def test_only_four_tickets_have_no_host_cancellation(tickets):
    missing = [k for k, t in tickets.items() if not host_cancelled_in_window(t)]
    assert missing == ["0003", "0019", "0038", "0051"]
