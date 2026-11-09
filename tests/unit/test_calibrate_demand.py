from __future__ import annotations

import pytest

from simulator.models.config import load_config
from tools.calibrate_demand import Metrics, Result, check, format_report, solve, with_demand, with_seed, write_config


@pytest.fixture(scope="module")
def config():
    return load_config("config/sim_config.yaml")


def metrics(peak=56.4, off=19.5, crowded=3.5) -> Metrics:
    return Metrics(peak, off, crowded, tuple(float(h) for h in range(24)))


# --- Root finding ---


def test_solve_finds_the_zero_of_a_rising_function():
    x = solve(lambda v: 10 * v - 25, first=1.0, low=0.01, high=100, tolerance=0.01)
    assert x == pytest.approx(2.5, abs=0.01)


def test_solve_returns_the_start_when_it_is_already_close_enough():
    calls = []

    def error(v):
        calls.append(v)
        return 0.1

    assert solve(error, first=3.0, low=0.01, high=10, tolerance=0.5) == 3.0
    assert len(calls) == 1


def test_solve_keeps_guesses_inside_the_limits():
    seen = []

    def error(v):
        seen.append(v)
        return 5 * v - 1000  # zero is far above the upper limit

    best = solve(error, first=1.0, low=0.5, high=4.0, tolerance=0.1)
    assert all(0.5 <= v <= 4.0 for v in seen)
    assert best == pytest.approx(4.0)


def test_solve_survives_a_flat_function():
    assert solve(lambda v: 7.0, first=2.0, low=0.01, high=10, tolerance=0.1, max_steps=5) > 0


def test_solve_handles_a_stepped_function():
    x = solve(lambda v: float(int(v * 2)) - 5, first=1.0, low=0.01, high=100, tolerance=0.6)
    assert 2.0 <= x <= 3.2


# --- Targets ---


def test_check_accepts_values_within_tolerance(config):
    assert check(metrics(), config) == {"peak": True, "off_peak": True, "crowded": True}
    assert all(check(metrics(61.0, 24.0, 8.0), config).values())


def test_check_rejects_each_measure_independently(config):
    assert check(metrics(peak=62.0), config) == {"peak": False, "off_peak": True, "crowded": True}
    assert check(metrics(off=14.0), config)["off_peak"] is False
    assert check(metrics(crowded=9.0), config)["crowded"] is False


def test_report_shows_each_measure_and_the_verdict(config):
    text = format_report(metrics(crowded=12.0), config)
    assert "Peak mean occupancy" in text and "Off-peak" in text and ">= 85%" in text
    assert text.count("yes") == 2 and text.count("NO") == 1


# --- Config helpers ---


def test_with_demand_changes_only_the_named_values(config):
    tuned = with_demand(config, lambda_base=9.0)
    assert tuned.demand.lambda_base == 9.0
    assert tuned.demand.alighting_rate == config.demand.alighting_rate
    assert config.demand.lambda_base != 9.0  # the original is not modified


def test_with_seed_changes_the_seed(config):
    assert with_seed(config, 7).simulation.seed == 7


def test_write_config_replaces_only_the_three_values(tmp_path):
    path = tmp_path / "cfg.yaml"
    path.write_text(
        "demand:\n  # a comment that must survive\n  lambda_base: 3.0\n  alighting_rate: 0.12\n"
        "  off_peak_multiplier: 0.6\n  other: 1.0\nspeed:\n  sigma_kmph: 4\n",
        encoding="utf-8",
    )
    write_config(path, Result(2.5, 0.2, 0.15, metrics(), 10))
    text = path.read_text(encoding="utf-8")
    assert "lambda_base: 2.5" in text and "alighting_rate: 0.15" in text and "off_peak_multiplier: 0.2" in text
    assert "# a comment that must survive" in text and "other: 1.0" in text and "sigma_kmph: 4" in text


def test_write_config_refuses_a_file_missing_a_value(tmp_path):
    path = tmp_path / "cfg.yaml"
    path.write_text("demand:\n  lambda_base: 3.0\n", encoding="utf-8")
    with pytest.raises(ValueError, match="alighting_rate"):
        write_config(path, Result(2.5, 0.2, 0.15, metrics(), 10))
    assert "lambda_base: 3.0" in path.read_text(encoding="utf-8")  # nothing was half-written


def test_written_values_load_back_through_the_config_model(tmp_path, config):
    text = open("config/sim_config.yaml", encoding="utf-8").read()
    path = tmp_path / "config" / "sim_config.yaml"
    path.parent.mkdir()
    path.write_text(text, encoding="utf-8")
    write_config(path, Result(1.234, 0.321, 0.2, metrics(), 1))
    loaded = load_config(path)
    assert (loaded.demand.lambda_base, loaded.demand.off_peak_multiplier, loaded.demand.alighting_rate) == (1.234, 0.321, 0.2)
