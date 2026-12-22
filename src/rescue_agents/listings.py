"""Loads the open Lisbon listings."""

import csv
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path


@dataclass(frozen=True)
class Listing:
    listing_id: str
    host_id: str
    neighborhood: str
    bedrooms: int
    max_guests: int
    title: str
    nightly_price: Decimal
    available_from: date
    available_to: date
    status: str
    instant_book: bool
    rating: Decimal | None


def load_listings(path: str | Path) -> list[Listing]:
    with open(path, newline="", encoding="utf-8") as file:
        return [_to_listing(row) for row in csv.DictReader(file)]


def _to_listing(row: dict[str, str]) -> Listing:
    return Listing(
        **{
            **row,
            "bedrooms": int(row["bedrooms"]),
            "max_guests": int(row["max_guests"]),
            "nightly_price": Decimal(row["nightly_price"]),
            "available_from": date.fromisoformat(row["available_from"]),
            "available_to": date.fromisoformat(row["available_to"]),
            "instant_book": row["instant_book"] == "True",
            "rating": Decimal(row["rating"]) if row["rating"] else None,
        }
    )
