"""Acceptance checks against the real BMTC feed (TC-01 and TC-09)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from simulator.gtfs_loader import process_feed
from simulator.models.config import load_config

pytestmark = pytest.mark.integration

CONFIG_PATH = Path(__file__).parents[2] / "config" / "sim_config.yaml"
config = load_config(CONFIG_PATH)


@pytest.fixture(scope="module")
def feed():
    if not (config.gtfs.raw_dir / "stop_times.txt").exists():
        pytest.skip("Real GTFS feed is not in data/gtfs_raw")
    return process_feed(config.gtfs.raw_dir, config.routes, config.gtfs.max_stop_snap_m)


def test_tc01_exactly_the_three_configured_routes(feed):
    assert sorted(feed.routes["route_id"]) == ["1066", "1097", "1695"]
    assert feed.routes["route_key"].tolist() == ["R1", "R2", "R3"]


def test_tc01_cumulative_distance_strictly_increases(feed):
    for _, shape in feed.shapes.groupby("shape_id"):
        assert shape["cum_dist_m"].iloc[0] == 0
        assert (np.diff(shape["cum_dist_m"]) > 0).all()


def test_every_route_has_both_directions(feed):
    assert (feed.trips.groupby("route_id")["direction_id"].nunique() == 2).all()


def test_tc09_visits_match_the_gtfs_trip_and_are_ordered(feed):
    raw = pd.read_csv(config.gtfs.raw_dir / "stop_times.txt", dtype=str, encoding="utf-8-sig")
    for leg in feed.trips.itertuples():
        visits = feed.stop_visits[
            (feed.stop_visits["route_id"] == leg.route_id)
            & (feed.stop_visits["direction_id"] == leg.direction_id)
        ]
        assert len(visits) == (raw["trip_id"] == leg.trip_id).sum()
        assert visits["stop_sequence"].tolist() == list(range(1, len(visits) + 1))
        assert (np.diff(visits["shape_dist_traveled_m"]) > 0).all()


def test_tc09_physical_stops_and_visits_are_reported_consistently(feed):
    summary = feed.summary
    assert summary["directional_stop_visits"] == len(feed.stop_visits)
    assert summary["unique_physical_stops"] == len(feed.stops)
    assert summary["unique_physical_stops"] <= summary["directional_stop_visits"]


def test_computed_lengths_agree_with_the_feed_within_one_percent(feed):
    for route in feed.summary["routes"]:
        for leg in route["legs"]:
            assert leg["computed_shape_length_m"] == pytest.approx(
                leg["feed_shape_length_m"], rel=0.01
            )
