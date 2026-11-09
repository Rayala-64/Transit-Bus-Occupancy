from __future__ import annotations

from datetime import time

import numpy as np
import pytest

from simulator.models.config import load_config
from simulator.passenger_sim import PassengerSimulator


@pytest.fixture(scope="module")
def sim() -> PassengerSimulator:
    config = load_config("config/sim_config.yaml")
    return PassengerSimulator(config.demand, config.fleet)


def run_stops(sim, seed, n, occupancy_start=0, clock=time(8, 30), band="hub"):
    rng = np.random.default_rng(seed)
    occupancy, results = occupancy_start, []
    for _ in range(n):
        result = sim.stop_event(rng, occupancy, clock, band, is_last_stop=False)
        results.append(result)
        occupancy = result.occupancy
    return results


def test_time_multiplier_by_period(sim):
    off_peak = sim._demand.off_peak_multiplier  # the calibration tool changes this value
    assert sim.time_multiplier(time(8, 0)) == 2.4
    assert sim.time_multiplier(time(8, 59)) == 2.4
    assert sim.time_multiplier(time(9, 0)) == 1.2  # morning shoulder starts, end of the peak is exclusive
    assert sim.time_multiplier(time(9, 59)) == 1.2
    assert sim.time_multiplier(time(10, 0)) == off_peak
    assert sim.time_multiplier(time(13, 0)) == 1.2
    assert sim.time_multiplier(time(17, 0)) == 2.5
    assert sim.time_multiplier(time(18, 0)) == 1.2  # evening shoulder
    assert sim.time_multiplier(time(19, 29)) == 1.2
    assert sim.time_multiplier(time(19, 30)) == off_peak
    assert sim.time_multiplier(time(23, 0)) == off_peak


def test_peak_flag_covers_the_shoulders_so_traffic_stays_slow(sim):
    # Demand drops in the shoulders (09-10, 18-19:30) but the roads are still congested.
    assert all(sim.is_peak(time(h, m)) for h, m in [(8, 0), (9, 30), (9, 59), (17, 0), (18, 30), (19, 29)])
    assert not any(sim.is_peak(time(h, m)) for h, m in [(7, 59), (10, 0), (16, 59), (19, 30)])


def test_peak_flag(sim):
    assert sim.is_peak(time(8, 30)) and sim.is_peak(time(18, 0))
    assert not sim.is_peak(time(13, 0)) and not sim.is_peak(time(3, 0))


def test_tc03_occupancy_invariants_over_10000_stops(sim):
    previous = 0
    for result in run_stops(sim, seed=1, n=10_000, band="origin"):
        assert 0 <= result.occupancy <= 60
        assert result.alighting <= previous
        assert result.boarding <= 60 - (previous - result.alighting)
        assert result.occupancy == previous + result.boarding - result.alighting
        assert result.seated + result.standing == result.occupancy
        assert result.seated <= 40
        assert result.available == 60 - result.occupancy
        previous = result.occupancy


def test_full_bus_cannot_take_more_passengers(sim):
    rng = np.random.default_rng(0)
    for _ in range(200):
        result = sim.stop_event(rng, 60, time(8, 30), "origin", is_last_stop=False)
        assert result.occupancy <= 60


def test_last_stop_empties_the_bus(sim):
    result = sim.stop_event(np.random.default_rng(0), 37, time(8, 30), "destination", is_last_stop=True)
    assert (result.boarding, result.alighting, result.occupancy) == (0, 37, 0)


def test_empty_bus_has_nobody_to_alight(sim):
    rng = np.random.default_rng(0)
    assert all(sim.stop_event(rng, 0, time(8, 30), "hub", False).alighting == 0 for _ in range(50))


def test_tc04_same_seed_gives_identical_results(sim):
    assert run_stops(sim, 42, 500) == run_stops(sim, 42, 500)


def test_different_seeds_differ(sim):
    assert run_stops(sim, 1, 500) != run_stops(sim, 2, 500)


def test_peak_boards_more_than_off_peak(sim):
    peak = sum(r.boarding for r in run_stops(sim, 7, 2000, clock=time(8, 30)))
    quiet = sum(r.boarding for r in run_stops(sim, 7, 2000, clock=time(22, 0)))
    assert peak > 2 * quiet


def test_previous_occupancy_out_of_range_is_rejected(sim):
    with pytest.raises(ValueError):
        sim.stop_event(np.random.default_rng(0), 61, time(8, 0), "hub", False)
