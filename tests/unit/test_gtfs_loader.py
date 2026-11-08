from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from simulator.gtfs_loader import (
    GTFSDataError,
    build_shape,
    haversine_m,
    parse_gtfs_time,
    peak_trips_in_progress,
    process_feed,
    select_representative_trip,
    snap_stops_to_shape,
    write_outputs,
)
from simulator.models.config import RouteConfig


def straight_shape(longitudes):
    lats = np.full(len(longitudes), 13.0)
    lons = np.array(longitudes, dtype=float)
    cum = np.r_[0.0, np.cumsum(haversine_m(lats[:-1], lons[:-1], lats[1:], lons[1:]))]
    return lats, lons, cum


# --- Distance ---


def test_haversine_one_degree_of_latitude():
    assert haversine_m(12.0, 77.0, 13.0, 77.0) == pytest.approx(111_195, abs=1)


def test_haversine_zero_and_symmetric():
    assert haversine_m(13.0, 77.5, 13.0, 77.5) == 0
    assert haversine_m(13.0, 77.5, 12.9, 77.6) == pytest.approx(haversine_m(12.9, 77.6, 13.0, 77.5))


def test_build_shape_orders_points_and_accumulates_distance():
    points = pd.DataFrame(
        {
            "shape_id": "S",
            "shape_pt_sequence": [2, 0, 1],
            "shape_pt_lat": [13.02, 13.00, 13.01],
            "shape_pt_lon": [77.5, 77.5, 77.5],
        }
    )
    shape = build_shape(points)
    assert shape["shape_pt_sequence"].tolist() == [0, 1, 2]
    assert shape["cum_dist_m"].iloc[0] == 0
    assert shape["cum_dist_m"].iloc[-1] == pytest.approx(haversine_m(13.0, 77.5, 13.02, 77.5))


def test_build_shape_removes_repeated_points_so_distance_strictly_increases():
    points = pd.DataFrame(
        {
            "shape_id": "S",
            "shape_pt_sequence": [0, 1, 2, 3],
            "shape_pt_lat": [13.00, 13.00, 13.00, 13.01],
            "shape_pt_lon": [77.5, 77.5, 77.5, 77.5],
        }
    )
    shape = build_shape(points)
    assert len(shape) == 2
    assert (np.diff(shape["cum_dist_m"]) > 0).all()


def test_build_shape_rejects_a_shape_with_one_distinct_point():
    points = pd.DataFrame(
        {
            "shape_id": "S",
            "shape_pt_sequence": [0, 1],
            "shape_pt_lat": [13.0, 13.0],
            "shape_pt_lon": [77.5, 77.5],
        }
    )
    with pytest.raises(GTFSDataError):
        build_shape(points)


# --- Placing stops on the shape ---


def test_snap_projects_between_points_rather_than_to_nearest_point():
    lats, lons, cum = straight_shape([77.50, 77.51])
    along, offset = snap_stops_to_shape(np.array([13.0]), np.array([77.505]), lats, lons, cum)
    assert along[0] == pytest.approx(cum[-1] / 2, abs=0.5)
    assert offset[0] == pytest.approx(0, abs=0.01)


def test_snap_reports_distance_from_the_line():
    lats, lons, cum = straight_shape([77.50, 77.51])
    # 0.001 degrees of latitude is about 111 m.
    _, offset = snap_stops_to_shape(np.array([13.001]), np.array([77.505]), lats, lons, cum)
    assert offset[0] == pytest.approx(111.2, abs=0.5)


def test_snap_only_moves_forward_on_an_out_and_back_shape():
    # Road goes east then returns west over the same line.
    lats, lons, cum = straight_shape([77.50, 77.51, 77.50])
    stop_lons = np.array([77.509, 77.501])
    # Without the forward-only rule both stops could land on the first half.
    along, _ = snap_stops_to_shape(np.full(2, 13.0), stop_lons, lats, lons, cum)
    assert along[1] > along[0]
    assert along[1] > cum[1]


# --- Choosing the trip ---


def trips_and_times(patterns: dict[str, list[str]], shapes: dict[str, str] | None = None):
    shapes = shapes or {}
    trips = pd.DataFrame(
        {"trip_id": list(patterns), "shape_id": [shapes.get(t, "S") for t in patterns]}
    )
    rows = [
        {"trip_id": trip, "stop_id": stop, "stop_sequence": i}
        for trip, stops in patterns.items()
        for i, stop in enumerate(stops, 1)
    ]
    return trips, pd.DataFrame(rows)


def test_representative_trip_uses_most_common_pattern():
    trips, times = trips_and_times({"1": ["A", "B", "C", "D"], "2": ["A", "B"], "3": ["A", "B"]})
    assert select_representative_trip(trips, times)["trip_id"] == "2"


def test_representative_trip_ignores_single_stop_trips():
    trips, times = trips_and_times({"1": ["A"], "2": ["A"], "3": ["A"], "4": ["A", "B"]})
    assert select_representative_trip(trips, times)["trip_id"] == "4"


def test_representative_trip_tie_is_resolved_the_same_way_regardless_of_input_order():
    trips, times = trips_and_times({"10": ["A", "B"], "9": ["A", "B"]})
    reversed_trips = trips.iloc[::-1]
    assert select_representative_trip(trips, times)["trip_id"] == "9"
    assert select_representative_trip(reversed_trips, times.iloc[::-1])["trip_id"] == "9"


def test_representative_trip_prefers_most_common_shape():
    trips, times = trips_and_times(
        {"1": ["A", "B"], "2": ["A", "B"], "3": ["A", "B"]}, {"1": "RARE", "2": "MAIN", "3": "MAIN"}
    )
    assert select_representative_trip(trips, times)["shape_id"] == "MAIN"


def test_representative_trip_requires_a_usable_trip():
    trips, times = trips_and_times({"1": ["A"]})
    with pytest.raises(GTFSDataError):
        select_representative_trip(trips, times)


# --- Timetable helpers ---


def test_parse_gtfs_time_handles_hours_past_midnight():
    assert parse_gtfs_time(pd.Series(["08:30:15", "25:00:00"])).tolist() == [30615, 90000]


def test_peak_trips_counts_overlap_and_time():
    assert peak_trips_in_progress(np.array([0, 10, 20]), np.array([30, 40, 25])) == (3, 20)


def test_peak_trips_does_not_count_back_to_back_trips_as_overlapping():
    assert peak_trips_in_progress(np.array([0, 10]), np.array([10, 20]))[0] == 1


def test_peak_trips_ignores_zero_length_trips():
    assert peak_trips_in_progress(np.array([5]), np.array([5])) == (0, 0)


# --- Whole feed ---


def test_process_feed_builds_both_directions(mini_feed_dir, mini_route):
    feed = process_feed(mini_feed_dir, [mini_route], max_snap_m=150)
    assert feed.trips["direction_id"].tolist() == [0, 1]
    assert feed.trips["num_stops"].tolist() == [3, 3]
    assert feed.stop_visits["stop_sequence"].tolist() == [1, 2, 3, 1, 2, 3]


def test_process_feed_separates_physical_stops_from_directional_visits(mini_feed_dir, mini_route):
    summary = process_feed(mini_feed_dir, [mini_route], max_snap_m=150).summary
    assert summary["directional_stop_visits"] == 6
    assert summary["unique_physical_stops"] == 5  # A is shared by both directions
    assert summary["stops_used_in_both_directions"] == 1


def test_process_feed_stop_distances_increase_within_each_leg(mini_feed_dir, mini_route):
    visits = process_feed(mini_feed_dir, [mini_route], max_snap_m=150).stop_visits
    for _, leg in visits.groupby("direction_id"):
        assert (np.diff(leg["shape_dist_traveled_m"]) > 0).all()


def test_process_feed_schedule_offsets_start_at_zero(mini_feed_dir, mini_route):
    visits = process_feed(mini_feed_dir, [mini_route], max_snap_m=150).stop_visits
    assert visits[visits["direction_id"] == 0]["scheduled_offset_sec"].tolist() == [0, 300, 600]


def test_process_feed_summary_counts_only_valid_trips(mini_feed_dir, mini_route):
    route = process_feed(mini_feed_dir, [mini_route], max_snap_m=150).summary["routes"][0]
    assert route["legs"][0]["trips_per_day"] == 2  # trip 13 has a single stop
    assert route["peak_trips_in_progress"] == 2
    assert route["peak_time"] == "08:04"


def test_process_feed_keeps_non_ascii_route_names(mini_feed_dir, mini_route, tmp_path):
    feed = process_feed(mini_feed_dir, [mini_route], max_snap_m=150)
    output = tmp_path / "out"
    write_outputs(feed, mini_feed_dir, output)
    assert "⇔" in (output / "routes.csv").read_text(encoding="utf-8")


def test_write_outputs_creates_every_reference_file(mini_feed_dir, mini_route, tmp_path):
    feed = process_feed(mini_feed_dir, [mini_route], max_snap_m=150)
    output = tmp_path / "out"
    write_outputs(feed, mini_feed_dir, output)
    for name in ["routes.csv", "trips.csv", "stops.csv", "route_stop_visits.csv", "shapes.csv"]:
        assert (output / name).stat().st_size > 0
    manifest = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["feed"]["licence"] == "ODbL 1.0"


def test_process_feed_is_repeatable(mini_feed_dir, mini_route):
    first = process_feed(mini_feed_dir, [mini_route], max_snap_m=150)
    second = process_feed(mini_feed_dir, [mini_route], max_snap_m=150)
    pd.testing.assert_frame_equal(first.stop_visits, second.stop_visits)
    pd.testing.assert_frame_equal(first.shapes, second.shapes)
    assert first.summary == second.summary


# --- Bad data must fail loudly ---


def test_missing_file_is_reported(mini_feed_dir, mini_route):
    (mini_feed_dir / "shapes.txt").unlink()
    with pytest.raises(GTFSDataError, match="shapes.txt"):
        process_feed(mini_feed_dir, [mini_route], max_snap_m=150)


def test_missing_column_is_reported(mini_feed_dir, mini_route):
    (mini_feed_dir / "stops.txt").write_text("stop_id,stop_name\nA,Alpha\n", encoding="utf-8")
    with pytest.raises(GTFSDataError, match="stop_lat"):
        process_feed(mini_feed_dir, [mini_route], max_snap_m=150)


def test_unknown_route_is_reported(mini_feed_dir):
    route = RouteConfig(key="R1", gtfs_route_id="999", short_name="NOPE")
    with pytest.raises(GTFSDataError, match="999"):
        process_feed(mini_feed_dir, [route], max_snap_m=150)


def test_route_without_weekday_service_is_reported(mini_feed_dir, mini_route):
    (mini_feed_dir / "calendar.txt").write_text(
        "service_id,monday,tuesday,wednesday,thursday,friday\n1,0,0,0,0,0\n", encoding="utf-8"
    )
    with pytest.raises(GTFSDataError, match="no weekday trips"):
        process_feed(mini_feed_dir, [mini_route], max_snap_m=150)


def test_route_name_mismatch_is_reported(mini_feed_dir):
    route = RouteConfig(key="R1", gtfs_route_id="100", short_name="WRONG")
    with pytest.raises(GTFSDataError, match="WRONG"):
        process_feed(mini_feed_dir, [route], max_snap_m=150)


def test_route_without_return_direction_is_reported(mini_feed_dir, mini_route):
    trips = mini_feed_dir / "trips.txt"
    kept = [line for line in trips.read_text(encoding="utf-8").splitlines() if ",1,S_DOWN," not in line]
    trips.write_text("\n".join(kept) + "\n", encoding="utf-8")
    with pytest.raises(GTFSDataError, match="direction 1"):
        process_feed(mini_feed_dir, [mini_route], max_snap_m=150)


def test_stop_too_far_from_route_is_reported(mini_feed_dir, mini_route):
    with pytest.raises(GTFSDataError, match="from the route line"):
        process_feed(mini_feed_dir, [mini_route], max_snap_m=0.001)
