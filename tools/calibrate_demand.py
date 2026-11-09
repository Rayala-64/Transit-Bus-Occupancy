"""Tunes the passenger-demand settings so simulated occupancy matches the targets.

The targets (config `calibration:`) are synthetic assumptions from the EDA:
  - mean occupancy at peak hours (08-09 and 17-18)
  - mean occupancy at all other hours
  - share of observations that are at least 85% full

How it works: run a 24-hour simulation, measure the three numbers, nudge a setting,
repeat. Each setting mainly controls one number:

  lambda_base          -> peak occupancy
  off_peak_multiplier  -> off-peak occupancy
  alighting_rate       -> how often buses get crowded (the 85% share)

Usage:
    python -m tools.calibrate_demand            # measure the current config only
    python -m tools.calibrate_demand --tune     # search for better values and print them
    python -m tools.calibrate_demand --tune --write   # ...and save them to the YAML file
"""

from __future__ import annotations

import argparse
import logging
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np

from simulator.models.config import SimConfig, load_config
from simulator.models.events import VehicleStatus
from simulator.passenger_sim import PassengerSimulator
from simulator.route_manager import RouteManager
from simulator.vehicle_sim import start_fleet

logger = logging.getLogger(__name__)

DEFAULT_CONFIG = Path(__file__).resolve().parent.parent / "config" / "sim_config.yaml"
CRITICAL_PCT = 85.0  # a bus this full counts towards the "crowded" share
PEAK_HOURS = (8, 17)  # 08:00-09:00 and 17:00-18:00 (PRD 7.2)
SIM_DATE = datetime(2026, 11, 9, tzinfo=UTC)


@dataclass(frozen=True)
class Metrics:
    peak_pct: float
    off_peak_pct: float
    critical_pct: float
    hourly_pct: tuple[float, ...]  # mean occupancy for each hour of the day


@dataclass(frozen=True)
class Result:
    lambda_base: float
    off_peak_multiplier: float
    alighting_rate: float
    metrics: Metrics
    evaluations: int


def with_demand(config: SimConfig, **changes: float) -> SimConfig:
    return config.model_copy(update={"demand": config.demand.model_copy(update=changes)})


def with_seed(config: SimConfig, seed: int) -> SimConfig:
    return config.model_copy(update={"simulation": config.simulation.model_copy(update={"seed": seed})})


def measure(config: SimConfig, routes: RouteManager) -> Metrics:
    """Run 24 simulated hours and measure occupancy.

    An observation is one bus at one tick while it is in service (at a stop or
    moving). Terminal layovers are left out because the bus is empty by rule.
    """
    passengers = PassengerSimulator(config.demand, config.fleet)
    fleet = start_fleet(config, routes, passengers, SIM_DATE)
    tick = config.simulation.tick_seconds
    hours: list[int] = []
    occupancy: list[int] = []
    for i in range(24 * 3600 // tick):
        now = SIM_DATE + timedelta(seconds=tick * i)
        for bus in fleet:
            in_service, _ = bus.advance(now)
            if in_service and bus.status is not VehicleStatus.COMPLETED:
                hours.append(now.hour)
                occupancy.append(bus.occupancy)

    hour = np.array(hours)
    percent = np.array(occupancy) / config.fleet.total_capacity * 100
    is_peak = np.isin(hour, PEAK_HOURS)
    return Metrics(
        peak_pct=float(percent[is_peak].mean()),
        off_peak_pct=float(percent[~is_peak].mean()),
        critical_pct=float((percent >= CRITICAL_PCT).mean() * 100),
        hourly_pct=tuple(float(percent[hour == h].mean()) for h in range(24)),
    )


def solve(
    error: Callable[[float], float], first: float, low: float, high: float, tolerance: float, max_steps: int = 8
) -> float:
    """Find x where error(x) is near 0, assuming error rises as x rises (secant method).

    Each guess is kept inside [low, high]. Returns the best x seen.
    """
    x0, e0 = first, error(first)
    if abs(e0) <= tolerance:
        return x0
    x1 = min(max(x0 * (0.8 if e0 > 0 else 1.25), low), high)
    best = (abs(e0), x0)
    for _ in range(max_steps):
        e1 = error(x1)
        if abs(e1) < best[0]:
            best = (abs(e1), x1)
        if abs(e1) <= tolerance:
            return x1
        slope = (e1 - e0) / (x1 - x0) if x1 != x0 else 0.0
        if slope <= 0:  # no usable slope (flat or noisy), so take a plain step
            x2 = x1 * (0.8 if e1 > 0 else 1.25)
        else:
            x2 = x1 - e1 / slope
        x0, e0 = x1, e1
        x1 = min(max(x2, low), high)
    return best[1]


def tune(
    config: SimConfig,
    routes: RouteManager,
    tolerance: float = 0.5,
    alpha_step: float = 0.03,
    max_alpha_tries: int = 1,
) -> Result:
    """Search for lambda_base and off_peak_multiplier.

    Order: tune lambda_base for peak, then off_peak_multiplier for off-peak, and
    repeat because each slightly affects the other. The alighting rate stays at
    its configured value. With max_alpha_tries > 1, if the crowded share is still
    outside tolerance, the alighting rate is raised a little and the search
    repeats (this made riders leave after only 3 stops, so it is off by default).
    """
    targets = config.calibration
    evaluations = 0
    cache: dict[tuple[float, float, float], Metrics] = {}

    def run(lam: float, off: float, alpha: float) -> Metrics:
        nonlocal evaluations
        key = (round(lam, 4), round(off, 4), round(alpha, 4))
        if key not in cache:
            evaluations += 1
            cache[key] = measure(with_demand(config, lambda_base=key[0], off_peak_multiplier=key[1], alighting_rate=key[2]), routes)
            logger.info("try lambda=%.3f off=%.3f alpha=%.3f -> peak %.1f off %.1f crowded %.1f",
                        *key, cache[key].peak_pct, cache[key].off_peak_pct, cache[key].critical_pct)
        return cache[key]

    lam, off, alpha = config.demand.lambda_base, config.demand.off_peak_multiplier, config.demand.alighting_rate
    best: tuple[float, Result] | None = None
    for _ in range(max_alpha_tries):
        for _ in range(3):  # peak and off-peak influence each other slightly, so repeat
            lam = solve(lambda x: run(x, off, alpha).peak_pct - targets.peak_mean_occupancy_pct,
                        lam, 0.05, 20.0, tolerance)
            off = solve(lambda x: run(lam, x, alpha).off_peak_pct - targets.off_peak_mean_occupancy_pct,
                        off, 0.01, 5.0, tolerance)
            m = run(lam, off, alpha)
            if (abs(m.peak_pct - targets.peak_mean_occupancy_pct) <= tolerance
                    and abs(m.off_peak_pct - targets.off_peak_mean_occupancy_pct) <= tolerance):
                break
        gap = abs(m.critical_pct - targets.critical_share_pct)
        result = Result(round(lam, 3), round(off, 3), round(alpha, 3), m, evaluations)
        if best is None or gap < best[0]:
            best = (gap, result)
        if gap <= targets.tolerance_points * 0.8:  # inside the tolerance with some margin
            break
        alpha += alpha_step
    assert best is not None
    return replace(best[1], evaluations=evaluations)


def check(metrics: Metrics, config: SimConfig) -> dict[str, bool]:
    """Is each number within the allowed tolerance of its target?"""
    t = config.calibration
    return {
        "peak": abs(metrics.peak_pct - t.peak_mean_occupancy_pct) <= t.tolerance_points,
        "off_peak": abs(metrics.off_peak_pct - t.off_peak_mean_occupancy_pct) <= t.tolerance_points,
        "crowded": abs(metrics.critical_pct - t.critical_share_pct) <= t.tolerance_points,
    }


def write_config(path: Path, result: Result) -> None:
    """Replace the three values in the YAML file, keeping the rest and its comments."""
    text = path.read_text(encoding="utf-8")
    for name, value in [
        ("lambda_base", result.lambda_base),
        ("alighting_rate", result.alighting_rate),
        ("off_peak_multiplier", result.off_peak_multiplier),
    ]:
        text, count = re.subn(rf"(^\s*{name}:\s*)[0-9.]+", rf"\g<1>{value}", text, flags=re.MULTILINE)
        if count != 1:
            raise ValueError(f"expected exactly one '{name}:' line in {path}, found {count}")
    path.write_text(text, encoding="utf-8")


def format_report(metrics: Metrics, config: SimConfig) -> str:
    t = config.calibration
    ok = check(metrics, config)
    rows = [
        ("Peak mean occupancy (08-09, 17-18)", metrics.peak_pct, t.peak_mean_occupancy_pct, ok["peak"]),
        ("Off-peak mean occupancy", metrics.off_peak_pct, t.off_peak_mean_occupancy_pct, ok["off_peak"]),
        ("Share of observations >= 85% full", metrics.critical_pct, t.critical_share_pct, ok["crowded"]),
    ]
    lines = [f"{'measure':<38}{'now':>8}{'target':>8}  within +/-{t.tolerance_points:g}?"]
    lines += [f"{name:<38}{now:>7.1f}%{target:>7.1f}%  {'yes' if good else 'NO'}" for name, now, target, good in rows]
    lines.append("Mean occupancy by hour (%): " + " ".join(f"{h:.0f}" for h in metrics.hourly_pct))
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Calibrate passenger demand to the occupancy targets.")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--tune", action="store_true", help="search for better values")
    parser.add_argument("--write", action="store_true", help="with --tune: save the values to the config file")
    parser.add_argument("--alpha-tries", type=int, default=1, metavar="N",
                        help="with --tune: also try raising alighting_rate, up to N alighting rates (default 1 = keep it)")
    args = parser.parse_args(argv)
    if args.write and not args.tune:
        parser.error("--write needs --tune")

    sys.stdout.reconfigure(encoding="utf-8")
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(message)s")
    config = load_config(args.config)
    routes = RouteManager(config.gtfs.processed_dir, [r.gtfs_route_id for r in config.routes])

    if not args.tune:
        print(format_report(measure(config, routes), config))
        return 0

    result = tune(config, routes, max_alpha_tries=args.alpha_tries)
    tuned = with_demand(
        config, lambda_base=result.lambda_base, off_peak_multiplier=result.off_peak_multiplier,
        alighting_rate=result.alighting_rate,
    )
    print(f"lambda_base: {result.lambda_base}\noff_peak_multiplier: {result.off_peak_multiplier}\n"
          f"alighting_rate: {result.alighting_rate}\n({result.evaluations} simulations)\n")
    print(format_report(result.metrics, tuned))
    if args.write:
        write_config(args.config, result)
        print(f"\nSaved to {args.config}")
    return 0 if all(check(result.metrics, tuned).values()) else 1


if __name__ == "__main__":
    sys.exit(main())
