"""TC-D06 to TC-D08: the GTFS reference loader and the start-up query, against the real TimescaleDB."""

from __future__ import annotations

import pytest

from db.db_writer import upsert
from db.gtfs_reference import PROCESSED_DIR_CHECK, load_gtfs, next_stop_lookup
from db.queries import recent_passenger_visits
from tests.db.conftest import count, passenger_row

pytestmark = pytest.mark.skipif(not PROCESSED_DIR_CHECK.exists(), reason="processed GTFS not built")


def test_tc_d06_loading_the_gtfs_twice_adds_no_rows(db):
    first = load_gtfs(db)
    assert load_gtfs(db) == first
    assert {t: count(db, t) for t in first} == first
    assert first["gtfs_route_stops"] == 248 and first["gtfs_stops"] == 181 and first["gtfs_routes"] == 3


def test_tc_d07_the_next_stop_lookup_answers_for_every_stop_of_a_leg(db):
    load_gtfs(db)
    lookup = next_stop_lookup(db)
    assert len(lookup) == 248
    assert lookup[("1097", 0, 1)] == "20921"  # the first stop of V-335E towards Kadugodi
    legs = {(route, direction) for route, direction, _ in lookup}
    assert len(legs) == 6
    for route, direction in legs:
        sequence = sorted(s for r, d, s in lookup if (r, d) == (route, direction))
        assert sequence == list(range(1, len(sequence) + 1))


def test_tc_d08_recent_visits_are_counted_back_from_the_newest_stored_event(db):
    # events every 2 minutes for 5 hours (150 events); ask for the last 2 hours
    upsert(db, "passenger_flow", [passenger_row(n) for n in range(150)])
    visits = recent_passenger_visits(db, hours=2)
    assert len(visits) == 61  # 2 hours / 2 minutes + the newest event itself
    stamps = [v["event_timestamp"] for v in visits]
    assert stamps == sorted(stamps) and stamps[-1] == passenger_row(149)["event_timestamp"]
    assert set(visits[0]) >= {"event_id", "vehicle_id", "route_id", "direction_id", "stop_id", "stop_sequence",
                              "boarding_count", "alighting_count", "current_occupancy", "total_capacity"}


def test_tc_d08_an_empty_table_gives_no_visits(db):
    assert recent_passenger_visits(db, hours=2) == []
