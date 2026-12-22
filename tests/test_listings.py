from collections import Counter
from datetime import date
from pathlib import Path

import pytest

from rescue_agents.listings import load_listings
from rescue_agents.policy import NEIGHBOURS

EXPORT = Path(__file__).parent.parent / "data" / "listings.csv"


@pytest.fixture(scope="module")
def listings():
    return load_listings(EXPORT)


def test_all_450_homes_load(listings):
    assert [home.listing_id for home in listings] == [f"LST-{n}" for n in range(100001, 100451)]


def test_what_the_export_holds(listings):
    assert Counter(home.status for home in listings) == {
        "available": 314,
        "on_hold": 104,
        "booked": 32,
    }
    assert sum(home.available_from == date(2026, 11, 17) for home in listings) == 94
    assert sum(home.rating is None for home in listings) == 23
    assert sum(home.instant_book for home in listings) == 266


def test_every_neighborhood_has_its_neighbours_listed(listings, tickets):
    areas = {x.neighborhood for x in [*listings, *tickets.values()]}
    assert areas == set(NEIGHBOURS)
