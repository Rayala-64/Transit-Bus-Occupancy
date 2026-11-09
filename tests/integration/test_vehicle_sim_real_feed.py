"""Runs the whole fleet on the real routes for 24 simulated hours."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from simulator.gtfs_loader import snap_stops_to_shape
from simulator.models.config import load_config
from simulator.models.events import VehicleStatus
from simulator.passenger_sim import PassengerSimulator
from simulator.route_manager import RouteManager
from simulator.vehicle_sim import (
    Bus,
    build_fleet,
    bus_rng,
    calibrate_leg_speed,
    expected_journey_sec,
)

pytestmark = pytest.mark.integration

MIDNIGHT = datetime(2026, 11, 9, 0, 0, tzinfo=timezone.utc)
TICK = 5


@pytest.fixture(scope="module")
def setup():
    config = load_config("config/sim_config.yaml")
    ids = [r.gtfs_route_id for r in config.routes]
    return config, RouteManager(config.gtfs.processed_dir, ids), PassengerSimulator(config.demand, config.fleet), ids


@pytest.fixture(scope="module")
def day(setup):
    """24 simulated hours for all 30 buses."""
    config, routes, passengers, _ = setup
    fleet = build_fleet(config, routes, passengers, MIDNIGHT)
    results = []
    for i in range(24 * 720):
        now = MIDNIGHT + timedelta(seconds=TICK * i)
        results.extend(r for r in (bus.step(now) for bus in fleet) if r is not None)
    return results


def legs_of(setup):
    _, routes, _, ids = setup
    return [routes.leg(route_id, d) for route_id in ids for d in (0, 1)]


def single_journey_minutes(setup, leg, start: datetime, seed: int) -> float:
    """Minutes from leaving the first stop to reaching the last stop."""
    config, _, passengers, _ = setup
    speed = calibrate_leg_speed(leg, config.speed, config.schedule.nominal_dwell_sec, TICK)
    bus = Bus("BMTC_R1_01", "x", {0: leg, 1: leg}, {0: speed, 1: speed}, 0, start, bus_rng(seed, 0), passengers, config)
    left = None
    for i in range(6 * 720):
        now = start + timedelta(seconds=TICK * i)
        snap = bus.step(now).snapshot
        if left is None and snap.status is VehicleStatus.IN_TRANSIT:
            left = now
        if snap.stop_sequence == leg.num_stops:
            return (now - left).total_seconds() / 60
    raise AssertionError("bus never finished the leg")


def test_expected_off_peak_journey_matches_the_timetable(setup):
    config, *_ = setup
    for leg in legs_of(setup):
        speed = calibrate_leg_speed(leg, config.speed, config.schedule.nominal_dwell_sec, TICK)
        expected = expected_journey_sec(leg, speed, config.speed, config.schedule.nominal_dwell_sec, TICK)
        assert expected == pytest.approx(float(leg.stop_offset_sec[-1]), rel=0.01)


def test_simulated_off_peak_journey_is_within_5_percent_of_the_timetable(setup):
    for leg in legs_of(setup):
        times = [single_journey_minutes(setup, leg, MIDNIGHT + timedelta(hours=20), s) for s in range(10)]
        scheduled = leg.stop_offset_sec[-1] / 60
        assert np.mean(times) == pytest.approx(scheduled, rel=0.05), f"{leg.route_id}/{leg.direction_id}"


def test_peak_journeys_are_5_to_25_percent_longer_than_off_peak(setup):
    # About 12% comes from the slower peak speed. The rest is longer dwell at busy stops.
    for leg in legs_of(setup):
        quiet = np.mean([single_journey_minutes(setup, leg, MIDNIGHT + timedelta(hours=20), s) for s in range(10)])
        peak = np.mean([single_journey_minutes(setup, leg, MIDNIGHT + timedelta(hours=8), s) for s in range(10)])
        assert 1.05 <= peak / quiet <= 1.25, f"{leg.route_id}/{leg.direction_id}: {peak / quiet:.3f}"


def test_tc04_whole_fleet_is_identical_across_two_runs(setup):
    config, routes, passengers, _ = setup

    def run_fleet():
        fleet = build_fleet(config, routes, passengers, MIDNIGHT)
        return [bus.step(MIDNIGHT + timedelta(seconds=TICK * i)) for i in range(1440) for bus in fleet]

    assert run_fleet() == run_fleet()


def test_fleet_has_thirty_uniquely_named_buses(setup):
    config, routes, passengers, _ = setup
    fleet = build_fleet(config, routes, passengers, MIDNIGHT)
    ids = [bus.vehicle_id for bus in fleet]
    assert len(set(ids)) == 30
    assert ids[0] == "BMTC_R1_01" and ids[-1] == "BMTC_R3_10"


def test_first_v335e_bus_starts_at_majestic(setup):
    config, routes, passengers, _ = setup
    bus = build_fleet(config, routes, passengers, MIDNIGHT)[0]
    visit = bus.step(MIDNIGHT).stop_visit
    leg = routes.leg("1097", 0)
    assert visit.direction_id == 0
    assert visit.stop_id == leg.stop_ids[0]
    assert "Kempegowda" in leg.stop_names[0]


def test_stop_sequence_matches_the_processed_file(setup):
    config, *_ = setup
    import pandas as pd

    visits = pd.read_csv(config.gtfs.processed_dir / "route_stop_visits.csv", dtype={"route_id": str})
    for (_, _), group in visits.groupby(["route_id", "direction_id"]):
        assert group["stop_sequence"].tolist() == list(range(1, len(group) + 1))


def test_tc02_every_bus_position_is_on_the_route_line(setup, day):
    _, routes, _, _ = setup
    grouped = defaultdict(list)
    for result in day[::7]:
        snap = result.snapshot
        grouped[(snap.route_id, snap.direction_id)].append(snap)
    for (route_id, direction), snaps in grouped.items():
        leg = routes.leg(route_id, direction)
        snaps.sort(key=lambda s: s.distance_m)
        lats, lons = np.array([s.latitude for s in snaps]), np.array([s.longitude for s in snaps])
        _, offsets = snap_stops_to_shape(lats, lons, leg.lats, leg.lons, leg.cum_dist_m)
        assert offsets.max() < 5


def test_tc07_speed_within_limits_all_day(day):
    moving = [r.snapshot.speed_kmph for r in day if r.snapshot.status is VehicleStatus.IN_TRANSIT]
    assert min(moving) >= 5 and max(moving) <= 40


def test_tc06_dwell_within_limits_all_day(day):
    dwells = [r.stop_visit.dwell_sec for r in day if r.stop_visit]
    assert min(dwells) >= 15 and max(dwells) <= 45
    assert all(d % TICK == 0 for d in dwells)


def test_tc08_directions_alternate_for_every_bus(day):
    starts = defaultdict(list)
    for result in day:
        visit = result.stop_visit
        if visit and visit.stop_sequence == 1:
            starts[visit.vehicle_id].append(visit.direction_id)
    assert len(starts) == 30
    for directions in starts.values():
        assert all(a != b for a, b in zip(directions, directions[1:]))


def test_tc08_bus_is_empty_during_every_layover(day):
    assert all(r.snapshot.occupancy == 0 for r in day if r.snapshot.status is VehicleStatus.COMPLETED)


def test_occupancy_stays_within_capacity(day):
    assert all(0 <= r.snapshot.occupancy <= 60 for r in day)


def test_delay_stays_bounded_all_day(day):
    delays = np.array([r.stop_visit and r.snapshot.delay_sec for r in day if r.stop_visit])
    assert np.abs(delays).max() < 30 * 60
