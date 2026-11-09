from __future__ import annotations

from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from simulator.gtfs_loader import haversine_m
from simulator.models.config import load_config
from simulator.models.events import VehicleStatus
from simulator.passenger_sim import PassengerSimulator
from simulator.route_manager import Leg
from simulator.vehicle_sim import (
    Bus,
    bus_rng,
    calibrate_leg_speed,
    delay_seconds,
    draw_segment_speed,
    dwell_seconds,
    expected_journey_sec,
    mean_speed,
    scheduled_arrival,
    stagger_wait_sec,
)

START = datetime(2026, 11, 9, 8, 0, tzinfo=timezone.utc)
TICK = 5


@pytest.fixture(scope="module")
def config():
    return load_config("config/sim_config.yaml")


@pytest.fixture(scope="module")
def passengers(config):
    return PassengerSimulator(config.demand, config.fleet)


def make_leg(direction: int = 0, num_stops: int = 6, trip: str = "t") -> Leg:
    lons = np.array([77.50, 77.51, 77.52, 77.53])
    lats = np.full(4, 13.0)
    cum = np.r_[0.0, np.cumsum(haversine_m(lats[:-1], lons[:-1], lats[1:], lons[1:]))]
    return Leg(
        route_id="1", direction_id=direction, trip_id=f"{trip}{direction}", shape_id="s", headsign="H",
        lats=lats, lons=lons, cum_dist_m=cum,
        stop_ids=tuple(f"D{direction}S{i}" for i in range(num_stops)),
        stop_names=tuple(f"Stop {i}" for i in range(num_stops)),
        stop_dist_m=np.linspace(0, cum[-1], num_stops),
        stop_offset_sec=np.arange(num_stops) * 150,
    )


def make_bus(config, passengers, seed=1, first_direction=0, departure=START) -> Bus:
    return Bus(
        vehicle_id="BMTC_R1_01", vehicle_name="KA-01-F-4500",
        legs={0: make_leg(0), 1: make_leg(1)},
        base_speeds={0: 20.0, 1: 20.0},
        first_direction=first_direction, first_departure=departure,
        rng=bus_rng(seed, 0), passengers=passengers, config=config,
    )


def run(bus: Bus, ticks: int, start=START):
    results = [bus.step(start + timedelta(seconds=TICK * i)) for i in range(ticks)]
    return [r for r in results if r is not None]


# --- Speed ---


def test_mean_speed_is_slower_at_peak(config):
    assert mean_speed(20, False, config.speed) == 20
    assert mean_speed(20, True, config.speed) == pytest.approx(20 * config.speed.peak_slowdown)


@pytest.mark.parametrize("mean", [3.0, 15.0, 39.0, 60.0])
def test_tc07_drawn_speed_stays_within_limits(config, mean):
    rng = np.random.default_rng(0)
    speeds = [draw_segment_speed(rng, mean, config.speed) for _ in range(5000)]
    assert min(speeds) >= 5 and max(speeds) <= 40


# --- Calibration ---


def test_calibrated_speed_reproduces_the_timetable(config):
    leg = make_leg(num_stops=6)
    speed = calibrate_leg_speed(leg, config.speed, 20, TICK)
    assert expected_journey_sec(leg, speed, config.speed, 20, TICK) == pytest.approx(750, abs=0.5)


def test_expected_journey_falls_as_speed_rises(config):
    leg = make_leg()
    times = [expected_journey_sec(leg, v, config.speed, 20, TICK) for v in (10, 20, 30)]
    assert times[0] > times[1] > times[2]


def test_expected_journey_counts_dwell_only_at_intermediate_stops(config):
    leg = make_leg(num_stops=6)
    no_dwell = expected_journey_sec(leg, 20, config.speed, 0, TICK)
    assert expected_journey_sec(leg, 20, config.speed, 20, TICK) - no_dwell == pytest.approx(4 * 20)


def test_impossible_timetable_returns_the_speed_limit(config):
    leg = make_leg()
    fast = Leg(**{**leg.__dict__, "stop_offset_sec": leg.stop_offset_sec / 100})
    assert calibrate_leg_speed(fast, config.speed, 20, TICK) == pytest.approx(config.speed.max_kmph)


# --- Dwell ---


@pytest.mark.parametrize(
    ("boarding", "alighting", "expected"),
    [(0, 0, 15), (1, 1, 20), (10, 0, 20), (12, 0, 25), (30, 30, 45), (200, 0, 45)],
)
def test_tc06_dwell_follows_the_formula(config, boarding, alighting, expected):
    assert dwell_seconds(boarding, alighting, config.dwell, TICK) == expected


# --- Delay ---


def test_scheduled_arrival_uses_timetable_offset():
    assert scheduled_arrival(make_leg(), 2, START) == START + timedelta(seconds=300)


def test_delay_without_noise_is_exact():
    rng = np.random.default_rng(0)
    assert delay_seconds(START + timedelta(seconds=90), START, rng, 0) == 90
    assert delay_seconds(START, START + timedelta(seconds=30), rng, 0) == -30


# --- The bus ---


def test_bus_is_silent_before_its_first_departure(config, passengers):
    bus = make_bus(config, passengers, departure=START + timedelta(seconds=60))
    assert bus.step(START) is None
    assert bus.step(START + timedelta(seconds=55)) is None
    assert bus.step(START + timedelta(seconds=60)) is not None


def test_first_tick_is_at_the_first_stop_with_a_passenger_visit(config, passengers):
    result = make_bus(config, passengers).step(START)
    assert result.snapshot.status is VehicleStatus.AT_STOP
    assert result.snapshot.stop_sequence == 1 and result.snapshot.delay_sec == 0
    assert result.stop_visit.stop_id == "D0S0" and result.stop_visit.passengers.alighting == 0


def test_bus_stops_at_every_stop_in_order(config, passengers):
    visits = [r.stop_visit for r in run(make_bus(config, passengers), 400) if r.stop_visit]
    first_leg = visits[:6]
    assert [v.stop_sequence for v in first_leg] == [1, 2, 3, 4, 5, 6]
    assert all(v.direction_id == 0 for v in first_leg)


def test_bus_does_not_move_while_at_a_stop_or_in_layover(config, passengers):
    results = run(make_bus(config, passengers), 400)
    for result in results:
        snap = result.snapshot
        if snap.status is not VehicleStatus.IN_TRANSIT:
            assert snap.speed_kmph == 0


def test_distance_only_grows_within_a_leg(config, passengers):
    snaps = [r.snapshot for r in run(make_bus(config, passengers), 300)]
    first_leg = [s for s in snaps if s.direction_id == 0]
    assert all(b.distance_m >= a.distance_m for a, b in zip(first_leg, first_leg[1:]))


def test_next_stop_is_none_at_the_end_of_a_leg(config, passengers):
    snaps = [r.snapshot for r in run(make_bus(config, passengers), 400)]
    completed = next(s for s in snaps if s.status is VehicleStatus.COMPLETED)
    assert completed.next_stop_id is None and completed.stop_sequence == 6


def test_layover_lasts_exactly_the_configured_time(config, passengers):
    snaps = [r.snapshot for r in run(make_bus(config, passengers), 400)]
    completed = [s for s in snaps if s.status is VehicleStatus.COMPLETED and s.direction_id == 0]
    assert len(completed) * TICK == config.schedule.layover_sec


def test_tc08_directions_alternate_and_each_leg_ends_empty(config, passengers):
    results = run(make_bus(config, passengers), 1500)
    directions = [r.stop_visit.direction_id for r in results if r.stop_visit and r.stop_visit.stop_sequence == 1]
    assert len(directions) >= 4
    assert directions == [i % 2 for i in range(len(directions))]
    assert all(r.snapshot.occupancy == 0 for r in results if r.snapshot.status is VehicleStatus.COMPLETED)


def test_bus_can_start_in_direction_one(config, passengers):
    assert make_bus(config, passengers, first_direction=1).step(START).snapshot.direction_id == 1


def test_tc06_dwell_time_is_actually_held(config, passengers):
    results = run(make_bus(config, passengers), 400)
    arrivals = [(i, r.stop_visit) for i, r in enumerate(results) if r.stop_visit]
    for (index, visit), (_, _) in zip(arrivals, arrivals[1:]):
        if visit.stop_sequence == 6:
            continue
        ticks_at_stop = visit.dwell_sec // TICK
        assert results[index + ticks_at_stop - 1].snapshot.status is VehicleStatus.AT_STOP
        assert results[index + ticks_at_stop].snapshot.status is VehicleStatus.IN_TRANSIT


def test_tc04_same_seed_gives_identical_ticks(config, passengers):
    first = run(make_bus(config, passengers, seed=42), 800)
    second = run(make_bus(config, passengers, seed=42), 800)
    assert first == second


def test_different_seeds_give_different_ticks(config, passengers):
    assert run(make_bus(config, passengers, seed=1), 800) != run(make_bus(config, passengers, seed=2), 800)


def test_processing_order_of_buses_does_not_matter(config, passengers):
    forward = [make_bus(config, passengers, seed=s) for s in (1, 2)]
    backward = [make_bus(config, passengers, seed=s) for s in (1, 2)]
    log_forward, log_backward = {1: [], 2: []}, {1: [], 2: []}
    for i in range(600):
        now = START + timedelta(seconds=TICK * i)
        log_forward[1].append(forward[0].step(now))
        log_forward[2].append(forward[1].step(now))
        log_backward[2].append(backward[1].step(now))
        log_backward[1].append(backward[0].step(now))
    assert log_forward == log_backward


# --- Fleet helpers ---


def test_stagger_spreads_ten_buses_evenly_around_the_round_trip():
    cycle = 10_000
    phases = set()
    for index in range(10):
        wait = stagger_wait_sec(index, 10, cycle)
        start_phase = 0 if index % 2 == 0 else cycle / 2
        phases.add(round((start_phase - wait) % cycle))
    assert phases == {i * 1000 for i in range(10)}
