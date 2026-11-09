"""TC-05 and TC-10: does the simulated occupancy match the targets? (real routes, 24 h runs)"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from simulator.models.config import load_config
from simulator.passenger_sim import PassengerSimulator
from simulator.route_manager import RouteManager
from simulator.vehicle_sim import start_fleet
from tools.calibrate_demand import measure, with_seed

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def config():
    return load_config("config/sim_config.yaml")


@pytest.fixture(scope="module")
def routes(config):
    return RouteManager(config.gtfs.processed_dir, [r.gtfs_route_id for r in config.routes])


@pytest.fixture(scope="module")
def baseline(config, routes):
    return measure(config, routes)


def test_tc10_peak_occupancy_is_within_tolerance(baseline, config):
    target, tolerance = config.calibration.peak_mean_occupancy_pct, config.calibration.tolerance_points
    assert baseline.peak_pct == pytest.approx(target, abs=tolerance)


def test_tc10_off_peak_occupancy_is_within_tolerance(baseline, config):
    target, tolerance = config.calibration.off_peak_mean_occupancy_pct, config.calibration.tolerance_points
    assert baseline.off_peak_pct == pytest.approx(target, abs=tolerance)


@pytest.mark.parametrize("seed", [7, 99, 2026])
def test_tc10_holds_for_other_random_seeds(config, routes, seed):
    """The tuned values must not be a lucky fit to seed 42."""
    result = measure(with_seed(config, seed), routes)
    cal = config.calibration
    assert result.peak_pct == pytest.approx(cal.peak_mean_occupancy_pct, abs=cal.tolerance_points)
    assert result.off_peak_pct == pytest.approx(cal.off_peak_mean_occupancy_pct, abs=cal.tolerance_points)


def test_crowded_share_is_within_tolerance_of_the_reference(baseline, config):
    """The share of buses >= 85% full is not part of TC-10, but it is calibrated too (A27, A28)."""
    cal = config.calibration
    assert baseline.critical_pct == pytest.approx(cal.critical_share_pct, abs=cal.tolerance_points)


@pytest.mark.parametrize("seed", [7, 99, 2026])
def test_crowded_share_holds_for_other_random_seeds(config, routes, seed):
    cal = config.calibration
    result = measure(with_seed(config, seed), routes)
    assert result.critical_pct == pytest.approx(cal.critical_share_pct, abs=cal.tolerance_points)


def test_night_and_midday_demand_is_low_but_not_zero(baseline):
    """Buses are never empty outside the peaks (A27)."""
    hourly = baseline.hourly_pct
    night = sum(hourly[0:6]) / 6
    midday = sum(hourly[12:16]) / 4
    assert night >= 3, f"night occupancy {night:.1f}%"
    assert midday > 2 * night
    assert all(h >= 3 for h in hourly), f"an hour is almost empty: {[round(x) for x in hourly]}"


def test_tc05_occupancy_has_a_morning_and_an_evening_peak(baseline):
    hourly = baseline.hourly_pct
    morning = max(range(5, 13), key=hourly.__getitem__)
    evening = max(range(15, 24), key=hourly.__getitem__)
    assert morning in (8, 9), f"morning peak at {morning}:00"
    assert evening in (17, 18, 19), f"evening peak at {evening}:00"


def test_tc05_peaks_stand_clearly_above_midday_and_night(baseline):
    hourly = baseline.hourly_pct
    peaks = min(hourly[max(range(5, 13), key=hourly.__getitem__)], hourly[max(range(15, 24), key=hourly.__getitem__)])
    midday = sum(hourly[12:16]) / 4
    night = sum(hourly[0:6]) / 6
    assert peaks >= 1.2 * midday
    assert peaks >= 5 * night


def test_tc05_there_is_a_dip_between_the_two_peaks(baseline):
    hourly = baseline.hourly_pct
    peaks = min(hourly[max(range(5, 13), key=hourly.__getitem__)], hourly[max(range(15, 24), key=hourly.__getitem__)])
    assert min(hourly[11:17]) < 0.8 * peaks


def test_measuring_twice_gives_identical_numbers(config, routes, baseline):
    assert measure(config, routes) == baseline


def test_advance_and_step_follow_the_same_bus_state(config, routes):
    """advance() is the fast path used by calibration, so it must match step()."""
    start = datetime(2026, 11, 9, 8, 0, tzinfo=UTC)
    passengers = PassengerSimulator(config.demand, config.fleet)
    stepped = start_fleet(config, routes, passengers, start)
    advanced = start_fleet(config, routes, passengers, start)
    for i in range(2000):
        now = start + timedelta(seconds=5 * i)
        for a, b in zip(stepped, advanced):
            result = a.step(now)
            in_service, _ = b.advance(now)
            assert (result is not None) == in_service
            assert a.occupancy == b.occupancy and a.status == b.status
