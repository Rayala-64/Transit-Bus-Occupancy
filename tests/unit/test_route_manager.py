from __future__ import annotations

import numpy as np
import pytest

from simulator.gtfs_loader import haversine_m, snap_stops_to_shape
from simulator.models.config import load_config
from simulator.route_manager import DESTINATION, HUB, ORIGIN, Leg, RouteDataError, RouteManager


def make_leg(num_stops: int = 6) -> Leg:
    lons = np.array([77.50, 77.51, 77.52])
    lats = np.full(3, 13.0)
    cum = np.r_[0.0, np.cumsum(haversine_m(lats[:-1], lons[:-1], lats[1:], lons[1:]))]
    return Leg(
        route_id="1", direction_id=0, trip_id="t", shape_id="s", headsign="H",
        lats=lats, lons=lons, cum_dist_m=cum,
        stop_ids=tuple(str(i) for i in range(num_stops)),
        stop_names=tuple(f"S{i}" for i in range(num_stops)),
        stop_dist_m=np.linspace(0, cum[-1], num_stops),
        stop_offset_sec=np.arange(num_stops) * 60,
    )


def test_position_at_start_middle_and_end():
    leg = make_leg()
    assert leg.position_at(0) == pytest.approx((13.0, 77.50))
    assert leg.position_at(leg.length_m / 2) == pytest.approx((13.0, 77.51), abs=1e-5)
    assert leg.position_at(leg.length_m) == pytest.approx((13.0, 77.52))


def test_position_is_clamped_outside_the_leg():
    leg = make_leg()
    assert leg.position_at(-50) == leg.position_at(0)
    assert leg.position_at(leg.length_m + 50) == leg.position_at(leg.length_m)


def test_bands_split_stops_into_thirds():
    leg = make_leg(6)
    assert [leg.band(i) for i in range(6)] == [ORIGIN, ORIGIN, HUB, HUB, DESTINATION, DESTINATION]


def test_bands_for_odd_stop_count_cover_all_three_bands():
    leg = make_leg(46)
    bands = {leg.band(i) for i in range(46)}
    assert bands == {ORIGIN, HUB, DESTINATION}


def test_missing_processed_files_are_reported(tmp_path):
    with pytest.raises(RouteDataError, match="gtfs_loader"):
        RouteManager(tmp_path, ["1097"])


# --- Real feed (integration) ---


@pytest.fixture(scope="module")
def manager_and_config():
    config = load_config("config/sim_config.yaml")
    ids = [r.gtfs_route_id for r in config.routes]
    return RouteManager(config.gtfs.processed_dir, ids), ids


@pytest.mark.integration
def test_every_route_has_both_legs_with_increasing_stops(manager_and_config):
    manager, ids = manager_and_config
    for route_id in ids:
        for direction in (0, 1):
            leg = manager.leg(route_id, direction)
            assert leg.num_stops >= 2
            assert (np.diff(leg.stop_dist_m) > 0).all()
            assert leg.stop_dist_m[-1] <= leg.length_m + 1


@pytest.mark.integration
def test_tc02_interpolated_points_stay_on_the_route_line(manager_and_config):
    manager, ids = manager_and_config
    for route_id in ids:
        for direction in (0, 1):
            leg = manager.leg(route_id, direction)
            distances = np.linspace(0, leg.length_m, 2000)
            lats = np.interp(distances, leg.cum_dist_m, leg.lats)
            lons = np.interp(distances, leg.cum_dist_m, leg.lons)
            _, offsets = snap_stops_to_shape(lats, lons, leg.lats, leg.lons, leg.cum_dist_m)
            assert offsets.max() < 5, f"{route_id}/{direction}: {offsets.max():.2f} m off the line"
