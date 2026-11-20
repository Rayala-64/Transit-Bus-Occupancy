"""The GTFS reference rows, read from the real processed files (no database needed)."""

from __future__ import annotations

from pathlib import Path

import pytest

from db.db_writer import TABLES, prepare_rows
from db.gtfs_reference import reference_rows

PROCESSED = Path("data/gtfs_processed")
pytestmark = pytest.mark.skipif(not (PROCESSED / "route_stop_visits.csv").exists(), reason="processed GTFS not built")


@pytest.fixture(scope="module")
def rows():
    return reference_rows(PROCESSED)


def test_all_reference_tables_are_produced_with_the_registry_columns(rows):
    assert set(rows) == {"gtfs_routes", "gtfs_stops", "gtfs_route_stops", "gtfs_shapes", "gtfs_route_shapes"}
    for table, table_rows in rows.items():
        assert table_rows and all(set(r) == set(TABLES[table].columns) for r in table_rows)


def test_every_leg_has_exactly_one_existing_polyline(rows):
    """Phase 4 amendment A2: 3 routes x 2 directions = 6 legs, each linked to a real shape (the ids are spelt inconsistently)."""
    legs = rows["gtfs_route_shapes"]
    assert len(legs) == 6 and len({(r["route_id"], r["direction_id"]) for r in legs}) == 6
    shape_ids = {r["shape_id"] for r in rows["gtfs_shapes"]}
    assert all(r["shape_id"] in shape_ids for r in legs)
    assert len({r["shape_id"] for r in legs}) == 6  # no two legs share a polyline


def test_row_counts_match_the_feed(rows):
    assert len(rows["gtfs_routes"]) == 3 and len(rows["gtfs_stops"]) == 181
    assert len(rows["gtfs_route_stops"]) == 248 and len(rows["gtfs_shapes"]) > 1000


def test_no_row_is_lost_or_merged_by_the_table_keys(rows):
    for table, table_rows in rows.items():
        assert len(prepare_rows(TABLES[table], table_rows)) == len(table_rows), table


def test_every_leg_has_consecutive_stop_numbers_from_one(rows):
    legs = {}
    for r in rows["gtfs_route_stops"]:
        legs.setdefault((r["route_id"], r["direction_id"]), []).append(r["stop_sequence"])
    assert len(legs) == 6
    for key, sequence in legs.items():
        assert sorted(sequence) == list(range(1, len(sequence) + 1)), key


def test_every_stop_on_a_leg_exists_in_the_stops_table(rows):
    known = {r["stop_id"] for r in rows["gtfs_stops"]}
    assert all(r["stop_id"] in known for r in rows["gtfs_route_stops"])


def test_distance_along_a_leg_never_decreases(rows):
    legs = {}
    for r in sorted(rows["gtfs_route_stops"], key=lambda r: (r["route_id"], r["direction_id"], r["stop_sequence"])):
        legs.setdefault((r["route_id"], r["direction_id"]), []).append(r["cum_dist_m"])
    assert all(d == sorted(d) for d in legs.values())


def test_the_route_names_keep_their_special_characters(rows):
    assert any("⇔" in r["route_long_name"] for r in rows["gtfs_routes"])
