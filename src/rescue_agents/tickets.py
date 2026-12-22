"""Loads the guest tickets."""

import csv
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

ANSWER_KEY_COLUMN = "expected_outcome"


@dataclass(frozen=True)
class Ticket:
    ticket_id: str
    opened_at: datetime
    reservation_id: str
    guest_name: str
    guest_language: str
    original_listing_id: str
    original_listing_title: str
    neighborhood: str
    property_type: str
    bedrooms: int
    party_size: int
    check_in_date: date
    check_out_date: date
    nightly_price: Decimal
    total_paid: Decimal
    host_id: str
    host_cancelled_at: datetime | None
    host_last_reply_at: datetime | None
    guest_requested: str
    guest_message: str

    @property
    def nights(self) -> int:
        return (self.check_out_date - self.check_in_date).days


def load_tickets(path: str | Path) -> list[Ticket]:
    """Read tickets from a CSV file. Refuses a file that contains the answer key (FR-024)."""
    with open(path, newline="", encoding="utf-8") as file:
        reader = csv.DictReader(file)
        if ANSWER_KEY_COLUMN in (reader.fieldnames or []):
            raise ValueError(f"{path} contains the answer key column '{ANSWER_KEY_COLUMN}'")
        return [_to_ticket(row) for row in reader]


def _to_ticket(row: dict[str, str]) -> Ticket:
    return Ticket(
        **{
            **row,
            "opened_at": datetime.fromisoformat(row["opened_at"]),
            "bedrooms": int(row["bedrooms"]),
            "party_size": int(row["party_size"]),
            "check_in_date": date.fromisoformat(row["check_in_date"]),
            "check_out_date": date.fromisoformat(row["check_out_date"]),
            "nightly_price": Decimal(row["nightly_price"]),
            "total_paid": Decimal(row["total_paid"]),
            "host_cancelled_at": _optional_time(row["host_cancelled_at"]),
            "host_last_reply_at": _optional_time(row["host_last_reply_at"]),
        }
    )


def _optional_time(value: str) -> datetime | None:
    return datetime.fromisoformat(value) if value else None
