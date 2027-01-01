"""Boarding estimates in real minutes, shared by the trip view and assistant."""

from datetime import datetime
from math import ceil, isfinite
from pathlib import Path
from statistics import mean

import numpy as np

from backend.schemas import ApproachingBus, BusOut, DirectionOut, RouteOut, StopOut
from simulator.gtfs_loader import haversine_m, snap_stops_to_shape
from simulator.models.config import load_config

CONFIG = load_config(Path(__file__).resolve().parents[1] / "config/sim_config.yaml")
DWELL = CONFIG.schedule.nominal_dwell_sec
LAYOVER = CONFIG.schedule.layover_sec
MAX_AGE = 6 * CONFIG.simulation.tick_seconds
DEFAULT_SPEED = 20.0  # km/h when no bus on the route is moving


def position_m(bus: BusOut, leg: DirectionOut, start: float, end: float) -> float | None:
    """Project GPS onto just the current stretch, including bends and avoiding other legs."""
    if len(leg.polyline) < 2 or not (isfinite(bus.latitude) and isfinite(bus.longitude)):
        return None
    lat, lon = np.asarray(leg.polyline).T
    lengths = haversine_m(lat[:-1], lon[:-1], lat[1:], lon[1:])
    distances = np.r_[0.0, np.cumsum(lengths)]
    if end > distances[-1] + 1 or end <= start:
        return None
    segment = np.r_[start, distances[(distances > start) & (distances < end)], end]
    along, offset = snap_stops_to_shape(
        np.array([bus.latitude]), np.array([bus.longitude]),
        np.interp(segment, distances, lat), np.interp(segment, distances, lon), segment,
    )
    if offset[0] > CONFIG.gtfs.max_stop_snap_m:
        return None
    return float(along[0])


def travel_seconds(bus: BusOut, leg: DirectionOut, target: StopOut, typical_speed: float,
                   elapsed: float) -> float | None:
    """Time to arrive, excluding any dwell at the target."""
    current = leg.stops[bus.stop_sequence - 1]
    following = leg.stops[bus.stop_sequence]
    if current.stop_id != bus.current_stop_id or following.stop_id != bus.next_stop_id:
        return None
    speed = typical_speed
    position = current.cum_dist_m
    wait = 0.0
    if bus.vehicle_status == "AT_STOP":
        wait = max(0, DWELL - elapsed)
    else:
        position = position_m(bus, leg, current.cum_dist_m, following.cum_dist_m)
        if position is None:
            return None
        if CONFIG.speed.min_kmph <= bus.speed_kmph <= CONFIG.speed.max_kmph:
            speed = bus.speed_kmph
    first = (following.cum_dist_m - position) * 3.6 / speed
    later = (target.cum_dist_m - following.cum_dist_m) * 3.6 / typical_speed
    intermediate = target.sequence - following.sequence
    return wait + first + later + intermediate * DWELL


def boarding_options(route: RouteOut, direction: DirectionOut, stop: StopOut, buses: list[BusOut],
                     now: datetime, elapsed_by_bus: dict[str, float], limit: int) -> list[ApproachingBus]:
    """The simulator reverses each bus after its final stop and layover, even across platform IDs."""
    if stop.sequence == direction.stops[-1].sequence:
        return []
    speeds = [b.speed_kmph for b in buses if b.vehicle_status == "IN_TRANSIT"
              and CONFIG.speed.min_kmph <= b.speed_kmph <= CONFIG.speed.max_kmph
              and (now - b.telemetry_time).total_seconds() <= MAX_AGE]
    typical_speed = mean(speeds) if speeds else DEFAULT_SPEED
    legs = {leg.direction_id: leg for leg in route.directions}
    options = []
    for bus in buses:
        leg = legs.get(bus.direction_id)
        if leg is None or not 1 <= bus.stop_sequence <= len(leg.stops):
            continue
        returning = bus.direction_id != direction.direction_id
        if returning and stop.sequence != 1:
            continue
        target = leg.stops[-1] if returning else stop
        away = target.sequence - bus.stop_sequence
        if away < 0 or (away == 0 and bus.vehicle_status == "IN_TRANSIT"):
            continue
        if bus.vehicle_status == "COMPLETED" and (not returning or away != 0):
            continue

        elapsed = elapsed_by_bus.get(bus.vehicle_id, 0)
        age = (now - bus.telemetry_time).total_seconds()
        seconds = None
        status = "turnaround" if returning else "approaching"
        if 0 <= age <= MAX_AGE:
            if away > 0:
                seconds = travel_seconds(bus, leg, target, typical_speed, elapsed)
                if returning and seconds is not None:
                    seconds += DWELL + LAYOVER
            elif bus.vehicle_status == "COMPLETED":
                if bus.vehicle_id in elapsed_by_bus:
                    seconds = max(0, LAYOVER - elapsed)
            elif bus.vehicle_status == "AT_STOP":
                if returning:
                    seconds = max(0, DWELL - elapsed) + LAYOVER
                else:
                    status = "boarding"
                    seconds = 0

        if seconds is None:
            minutes = None
            if not returning:
                status = "unavailable"
        elif status == "boarding":
            minutes = 0
        else:
            minutes = max(1, ceil((seconds - age) / 60))
        options.append(ApproachingBus(bus=bus, stops_away=away, eta_minutes=minutes, boarding_status=status))

    options.sort(key=lambda item: (item.eta_minutes is None, item.eta_minutes, item.stops_away, item.bus.vehicle_id))
    return options[:limit]
