"""Bus movement: the state machine that drives one bus through its legs.

Each simulation tick a bus is in one state:

    (not started) -> AT_STOP -> IN_TRANSIT -> AT_STOP -> ... -> last stop
                        ^                                          |
                        +----- COMPLETED (terminal layover) <------+

Passenger counts come from PassengerSimulator and map positions from Leg. This
module knows nothing about Kafka or JSON: it returns plain records, and
event_generator.py turns them into events.

Speeds are calibrated from the GTFS timetable (Phase 1 PRD A21) so that buses do
not run systematically late or early.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta

import numpy as np

from simulator.models.config import DwellSettings, ScheduleSettings, SimConfig, SpeedSettings
from simulator.models.events import VehicleStatus
from simulator.passenger_sim import PassengerSimulator, StopResult
from simulator.route_manager import Leg, RouteManager

# Points used to average over the normal speed distribution in calibration.
_Z = np.linspace(-6, 6, 2001)
_Z_WEIGHTS = np.exp(-0.5 * _Z**2) / np.exp(-0.5 * _Z**2).sum()


# --- Speed ---


def mean_speed(base_kmph: float, is_peak: bool, speed: SpeedSettings) -> float:
    """Mean speed for this time of day. Peak traffic is slower than the base speed."""
    return base_kmph * speed.peak_slowdown if is_peak else base_kmph


def draw_segment_speed(rng: np.random.Generator, mean_kmph: float, speed: SpeedSettings) -> float:
    """One random speed for the stretch to the next stop, kept within the limits."""
    return float(np.clip(rng.normal(mean_kmph, speed.sigma_kmph), speed.min_kmph, speed.max_kmph))


def expected_journey_sec(
    leg: Leg, mean_kmph: float, speed: SpeedSettings, nominal_dwell_sec: float, tick_sec: int
) -> float:
    """Average time from leaving the first stop to reaching the last stop.

    Uses the average of 1/speed, not 1/average speed: slow stretches cost more
    time than fast stretches save. Reaching a stop between ticks costs half a
    tick on average, because arrival is only noticed at the next tick.
    """
    speeds = np.clip(mean_kmph + speed.sigma_kmph * _Z, speed.min_kmph, speed.max_kmph)
    seconds_per_metre = float((_Z_WEIGHTS * 3.6 / speeds).sum())
    distance = float(leg.stop_dist_m[-1] - leg.stop_dist_m[0])
    segments = leg.num_stops - 1
    return distance * seconds_per_metre + segments * tick_sec / 2 + (segments - 1) * nominal_dwell_sec


def calibrate_leg_speed(
    leg: Leg, speed: SpeedSettings, nominal_dwell_sec: float, tick_sec: int
) -> float:
    """Find the off-peak mean speed whose expected journey matches the timetable.

    Journey time falls steadily as speed rises, so bisection always converges.
    If the timetable is impossible within the speed limits, the nearest limit
    is returned.
    """
    target = float(leg.stop_offset_sec[-1] - leg.stop_offset_sec[0])
    low, high = speed.min_kmph, speed.max_kmph
    for _ in range(60):
        middle = (low + high) / 2
        if expected_journey_sec(leg, middle, speed, nominal_dwell_sec, tick_sec) > target:
            low = middle  # too slow, so the answer is faster
        else:
            high = middle
    return (low + high) / 2


# --- Time at and between stops ---


def dwell_seconds(boarding: int, alighting: int, dwell: DwellSettings, tick_sec: int) -> int:
    """Dwell = min + k * (boarding + alighting), kept in limits, rounded up to a tick."""
    raw = dwell.min_sec + dwell.sec_per_passenger * (boarding + alighting)
    limited = min(max(raw, dwell.min_sec), dwell.max_sec)
    return math.ceil(limited / tick_sec) * tick_sec


def scheduled_arrival(leg: Leg, stop_index: int, leg_departure: datetime) -> datetime:
    """Timetabled arrival at a stop, measured from when this leg actually left."""
    offset = leg.stop_offset_sec[stop_index] - leg.stop_offset_sec[0]
    return leg_departure + timedelta(seconds=int(offset))


def delay_seconds(
    actual: datetime, scheduled: datetime, rng: np.random.Generator, sigma_sec: float
) -> int:
    """Lateness in seconds, plus small noise. Negative means the bus is early."""
    return round((actual - scheduled).total_seconds() + float(rng.normal(0, sigma_sec)))


# --- Records the bus hands to the rest of the system ---


@dataclass(frozen=True)
class BusSnapshot:
    """Where a bus is and what it is doing at one tick."""

    timestamp: datetime
    vehicle_id: str
    vehicle_name: str
    route_id: str
    trip_id: str
    direction_id: int
    stop_sequence: int  # 1-based; the stop the bus is at or last left
    current_stop_id: str
    next_stop_id: str | None
    latitude: float
    longitude: float
    distance_m: float
    speed_kmph: float
    delay_sec: int
    occupancy: int
    status: VehicleStatus


@dataclass(frozen=True)
class StopVisit:
    """What happened when a bus arrived at a stop."""

    timestamp: datetime
    vehicle_id: str
    route_id: str
    trip_id: str
    direction_id: int
    stop_sequence: int
    stop_id: str
    previous_occupancy: int
    passengers: StopResult
    dwell_sec: int


@dataclass(frozen=True)
class TickResult:
    snapshot: BusSnapshot
    stop_visit: StopVisit | None  # set only on the tick the bus arrives at a stop


# --- The bus ---


class Bus:
    """One bus. It owns its RNG, so its results never depend on the other buses."""

    def __init__(
        self,
        vehicle_id: str,
        vehicle_name: str,
        legs: dict[int, Leg],
        base_speeds: dict[int, float],
        first_direction: int,
        first_departure: datetime,
        rng: np.random.Generator,
        passengers: PassengerSimulator,
        config: SimConfig,
    ) -> None:
        self.vehicle_id = vehicle_id
        self.vehicle_name = vehicle_name
        self._legs = legs
        self._base_speeds = base_speeds
        self._direction = first_direction
        self._first_departure = first_departure
        self._rng = rng
        self._passengers = passengers
        self._speed_cfg = config.speed
        self._dwell_cfg = config.dwell
        self._schedule_cfg = config.schedule
        self._tick = config.simulation.tick_seconds

        self._status: VehicleStatus | None = None  # None until the first departure
        self._stop_index = 0
        self._distance_m = 0.0
        self._speed_kmph = 0.0
        self._occupancy = 0
        self._delay_sec = 0
        self._wait_until = first_departure  # end of the current dwell or layover
        self._leg_departure = first_departure

    @property
    def _leg(self) -> Leg:
        return self._legs[self._direction]

    @property
    def occupancy(self) -> int:
        return self._occupancy

    @property
    def status(self) -> VehicleStatus | None:
        return self._status

    def shift_schedule(self, gap: timedelta) -> None:
        """Preserve the remaining dwell, layover and travel delay across pauses."""
        self._first_departure += gap
        self._wait_until += gap
        self._leg_departure += gap

    def step(self, now: datetime) -> TickResult | None:
        """Advance to the simulated time `now`. Returns None before the first departure."""
        in_service, visit = self.advance(now)
        return TickResult(self._snapshot(now), visit) if in_service else None

    def advance(self, now: datetime) -> tuple[bool, StopVisit | None]:
        """Move the bus to time `now` without building a snapshot (faster than step).

        Returns (in_service, stop_visit). Used when only the bus state matters,
        such as the warm-up and the demand calibration.
        """
        visit: StopVisit | None = None

        if self._status is None:
            if now < self._first_departure:
                return False, None
            visit = self._arrive(0, now)
        elif self._status is VehicleStatus.AT_STOP:
            if now >= self._wait_until:
                self._leave_stop(now)
        elif self._status is VehicleStatus.IN_TRANSIT:
            visit = self._drive(now)
        elif now >= self._wait_until:  # COMPLETED: the layover is over
            self._direction = 1 - self._direction
            visit = self._arrive(0, now)

        return True, visit

    def _drive(self, now: datetime) -> StopVisit | None:
        """Move one tick along the route. Returns the stop visit if the bus reached a stop."""
        self._distance_m += self._speed_kmph / 3.6 * self._tick
        next_index = self._stop_index + 1
        if self._distance_m >= self._leg.stop_dist_m[next_index]:
            return self._arrive(next_index, now)
        return None

    def _arrive(self, index: int, now: datetime) -> StopVisit:
        leg = self._leg
        previous = self._occupancy
        last_stop = index == leg.num_stops - 1

        self._stop_index = index
        self._distance_m = float(leg.stop_dist_m[index])  # never overshoot the stop
        self._speed_kmph = 0.0
        self._status = VehicleStatus.AT_STOP

        result = self._passengers.stop_event(self._rng, previous, now.time(), leg.band(index), last_stop)
        self._occupancy = result.occupancy
        dwell = dwell_seconds(result.boarding, result.alighting, self._dwell_cfg, self._tick)
        self._wait_until = now + timedelta(seconds=dwell)

        if index == 0:
            self._delay_sec = 0  # the leg's schedule only starts once it leaves
        else:
            self._delay_sec = delay_seconds(
                now,
                scheduled_arrival(leg, index, self._leg_departure),
                self._rng,
                self._schedule_cfg.delay_noise_sigma_sec,
            )

        return StopVisit(
            timestamp=now,
            vehicle_id=self.vehicle_id,
            route_id=leg.route_id,
            trip_id=leg.trip_id,
            direction_id=leg.direction_id,
            stop_sequence=index + 1,
            stop_id=leg.stop_ids[index],
            previous_occupancy=previous,
            passengers=result,
            dwell_sec=dwell,
        )

    def _leave_stop(self, now: datetime) -> None:
        if self._stop_index == self._leg.num_stops - 1:
            self._status = VehicleStatus.COMPLETED
            self._wait_until = now + timedelta(seconds=self._schedule_cfg.layover_sec)
            return
        if self._stop_index == 0:
            self._leg_departure = now
        peak = self._passengers.is_peak(now.time())
        mean = mean_speed(self._base_speeds[self._direction], peak, self._speed_cfg)
        self._speed_kmph = draw_segment_speed(self._rng, mean, self._speed_cfg)
        self._status = VehicleStatus.IN_TRANSIT

    def _snapshot(self, now: datetime) -> BusSnapshot:
        leg = self._leg
        index = self._stop_index
        latitude, longitude = leg.position_at(self._distance_m)
        return BusSnapshot(
            timestamp=now,
            vehicle_id=self.vehicle_id,
            vehicle_name=self.vehicle_name,
            route_id=leg.route_id,
            trip_id=leg.trip_id,
            direction_id=leg.direction_id,
            stop_sequence=index + 1,
            current_stop_id=leg.stop_ids[index],
            next_stop_id=leg.stop_ids[index + 1] if index + 1 < leg.num_stops else None,
            latitude=latitude,
            longitude=longitude,
            distance_m=self._distance_m,
            speed_kmph=self._speed_kmph,
            delay_sec=self._delay_sec,
            occupancy=self._occupancy,
            status=self._status,
        )


# --- Building the fleet ---


def stagger_wait_sec(bus_index: int, buses_per_route: int, cycle_sec: float) -> int:
    """Wait before a bus's first departure, spreading buses around the round trip.

    Even and odd buses start at opposite terminals, so each terminal sends out a
    bus every (2 * cycle / buses) seconds.
    """
    return int((bus_index // 2) * 2 * cycle_sec / buses_per_route)


def bus_rng(seed: int, bus_number: int) -> np.random.Generator:
    """An independent random stream for one bus, derived from (seed, bus_number)."""
    return np.random.default_rng(np.random.SeedSequence([seed, bus_number]))


def round_trip_sec(legs: dict[int, Leg], schedule: ScheduleSettings) -> float:
    """Timetabled time for one full out-and-back cycle, including layovers."""
    return sum(
        float(leg.stop_offset_sec[-1]) + schedule.layover_sec + schedule.nominal_dwell_sec for leg in legs.values()
    )


def warmup_seconds(config: SimConfig, routes: RouteManager) -> int:
    """Simulated time needed for every bus to have left, rounded up to a whole tick."""
    tick = config.simulation.tick_seconds
    buses = config.fleet.buses_per_route
    longest = 0
    for route in config.routes:
        legs = {d: routes.leg(route.gtfs_route_id, d) for d in (0, 1)}
        longest = max(longest, stagger_wait_sec(buses - 1, buses, round_trip_sec(legs, config.schedule)))
    return math.ceil(longest / tick) * tick


def start_fleet(
    config: SimConfig, routes: RouteManager, passengers: PassengerSimulator, start_time: datetime
) -> list[Bus]:
    """Build the fleet and run the silent warm-up, so every bus is in service at `start_time`."""
    tick = timedelta(seconds=config.simulation.tick_seconds)
    moment = start_time - timedelta(seconds=warmup_seconds(config, routes))
    fleet = build_fleet(config, routes, passengers, moment)
    while moment < start_time:
        for bus in fleet:
            bus.advance(moment)  # moves the bus, but no events are made
        moment += tick
    return fleet


def build_fleet(
    config: SimConfig, routes: RouteManager, passengers: PassengerSimulator, start: datetime
) -> list[Bus]:
    """Create every bus. IDs run BMTC_R1_01 .. BMTC_R3_10 (A2)."""
    fleet: list[Bus] = []
    buses_per_route = config.fleet.buses_per_route
    nominal_dwell = config.schedule.nominal_dwell_sec
    tick = config.simulation.tick_seconds

    for route_number, route in enumerate(config.routes):
        legs = {d: routes.leg(route.gtfs_route_id, d) for d in (0, 1)}
        base_speeds = {d: calibrate_leg_speed(leg, config.speed, nominal_dwell, tick) for d, leg in legs.items()}
        cycle = round_trip_sec(legs, config.schedule)
        for index in range(buses_per_route):
            bus_number = route_number * buses_per_route + index
            fleet.append(
                Bus(
                    vehicle_id=f"BMTC_{route.key}_{index + 1:02d}",
                    vehicle_name=f"KA-01-F-{4500 + bus_number}",  # synthetic registration
                    legs=legs,
                    base_speeds=base_speeds,
                    first_direction=index % 2,
                    first_departure=start + timedelta(seconds=stagger_wait_sec(index, buses_per_route, cycle)),
                    rng=bus_rng(config.simulation.seed, bus_number),
                    passengers=passengers,
                    config=config,
                )
            )
    return fleet
