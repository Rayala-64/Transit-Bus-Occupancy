"""Turns bus records into validated events, and optionally adds realistic defects.

Data flow:  TickResult -> EventGenerator -> DefectInjector -> sink (console or Kafka)

Nothing here knows about Kafka. Defects exist so that later phases can prove they
cope with bad data: Spark must drop duplicates and handle late events.
"""

from __future__ import annotations

import hashlib
import heapq
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import numpy as np

from simulator.models.config import DefectSettings
from simulator.models.events import PassengerFlowEvent, VehicleTelemetryEvent
from simulator.vehicle_sim import BusSnapshot, StopVisit, TickResult

Event = VehicleTelemetryEvent | PassengerFlowEvent
Clock = Callable[[], datetime]

TELEMETRY = "VEHICLE_TELEMETRY"
PASSENGER_FLOW = "PASSENGER_FLOW"
_PREFIXES = {TELEMETRY: "evt_tel_", PASSENGER_FLOW: "evt_pax_"}

# Keeps the defect stream separate from the bus streams, which use small numbers.
_DEFECT_STREAM = 1_000_000


def wall_clock() -> datetime:
    return datetime.now(UTC)


def make_event_id(seed: int, event_type: str, counter: int) -> str:
    """Repeatable ID: the same seed and position always give the same ID (PRD 7.3)."""
    digest = hashlib.sha1(f"{seed}|{event_type}|{counter}".encode()).hexdigest()
    return _PREFIXES[event_type] + digest[:16]


def telemetry_event(snapshot: BusSnapshot, event_id: str, ingested_at: datetime) -> VehicleTelemetryEvent:
    return VehicleTelemetryEvent(
        event_id=event_id,
        event_timestamp=snapshot.timestamp,
        ingested_at=ingested_at,
        vehicle_id=snapshot.vehicle_id,
        vehicle_name=snapshot.vehicle_name,
        route_id=snapshot.route_id,
        trip_id=snapshot.trip_id,
        direction_id=snapshot.direction_id,
        stop_sequence=snapshot.stop_sequence,
        latitude=round(snapshot.latitude, 6),
        longitude=round(snapshot.longitude, 6),
        speed_kmph=round(snapshot.speed_kmph, 1),
        current_stop_id=snapshot.current_stop_id,
        next_stop_id=snapshot.next_stop_id,
        delay_sec=snapshot.delay_sec,
        vehicle_status=snapshot.status,
    )


def passenger_event(
    visit: StopVisit, total_capacity: int, event_id: str, ingested_at: datetime
) -> PassengerFlowEvent:
    counts = visit.passengers
    return PassengerFlowEvent(
        event_id=event_id,
        event_timestamp=visit.timestamp,
        ingested_at=ingested_at,
        vehicle_id=visit.vehicle_id,
        route_id=visit.route_id,
        trip_id=visit.trip_id,
        direction_id=visit.direction_id,
        stop_sequence=visit.stop_sequence,
        stop_id=visit.stop_id,
        boarding_count=counts.boarding,
        alighting_count=counts.alighting,
        previous_occupancy=visit.previous_occupancy,
        current_occupancy=counts.occupancy,
        total_capacity=total_capacity,
        available_capacity=counts.available,
        seated_passengers=counts.seated,
        standing_passengers=counts.standing,
    )


class EventGenerator:
    """Numbers the events and builds them. Same seed and ticks give the same IDs."""

    def __init__(self, seed: int, total_capacity: int, clock: Clock = wall_clock) -> None:
        self._seed = seed
        self._capacity = total_capacity
        self._clock = clock
        self._counters = {TELEMETRY: 0, PASSENGER_FLOW: 0}

    def _next_id(self, event_type: str) -> str:
        event_id = make_event_id(self._seed, event_type, self._counters[event_type])
        self._counters[event_type] += 1
        return event_id

    def events_for(self, result: TickResult) -> list[Event]:
        """One telemetry event per tick, plus a passenger event when the bus reached a stop."""
        now = self._clock()
        events: list[Event] = [telemetry_event(result.snapshot, self._next_id(TELEMETRY), now)]
        if result.stop_visit is not None:
            event_id = self._next_id(PASSENGER_FLOW)
            events.append(passenger_event(result.stop_visit, self._capacity, event_id, now))
        return events


@dataclass
class DefectStats:
    """What the injector actually did, for checking against the configured rates."""

    events_in: int = 0
    duplicates: int = 0
    late: int = 0
    very_late: int = 0


class DefectInjector:
    """Sends some events twice and holds others back so they arrive late.

    Each event gets at most one defect. A late event keeps its original
    event_timestamp, so it arrives out of order, which is exactly what Spark's
    watermark has to handle. ingested_at shows when it really was sent.
    """

    def __init__(self, settings: DefectSettings, seed: int, clock: Clock = wall_clock) -> None:
        self._settings = settings
        self._clock = clock
        self._rng = np.random.default_rng(np.random.SeedSequence([seed, _DEFECT_STREAM]))
        self._held: list[tuple[datetime, int, Event]] = []  # (release time, order, event)
        self._order = 0
        self.stats = DefectStats()

    def process(self, events: list[Event], now: datetime) -> list[Event]:
        """Return the events to send at simulated time `now`."""
        if not self._settings.enabled:
            return events
        output = self._release(now)
        for event in events:
            self.stats.events_in += 1
            output.extend(self._apply_defect(event, now))
        return output

    def flush(self) -> list[Event]:
        """Release everything still held back, so a finished run loses no events."""
        held = sorted(self._held, key=lambda item: item[:2])
        self._held = []
        return [self._restamp(event) for _, _, event in held]

    def _apply_defect(self, event: Event, now: datetime) -> list[Event]:
        s = self._settings
        draw = float(self._rng.random())
        if draw < s.duplicate_rate:
            self.stats.duplicates += 1
            return [event, self._restamp(event)]
        if draw < s.duplicate_rate + s.late_rate:
            self.stats.late += 1
            self._hold(event, now, s.late_min_sec, s.late_max_sec)
            return []
        if draw < s.duplicate_rate + s.late_rate + s.very_late_rate:
            self.stats.very_late += 1
            self._hold(event, now, s.very_late_min_sec, s.very_late_max_sec)
            return []
        return [event]

    def _hold(self, event: Event, now: datetime, low: int, high: int) -> None:
        release = now + timedelta(seconds=int(self._rng.integers(low, high + 1)))
        heapq.heappush(self._held, (release, self._order, event))
        self._order += 1  # breaks ties, so the order never depends on comparing events

    def _release(self, now: datetime) -> list[Event]:
        released = []
        while self._held and self._held[0][0] <= now:
            released.append(self._restamp(heapq.heappop(self._held)[2]))
        return released

    def _restamp(self, event: Event) -> Event:
        return event.model_copy(update={"ingested_at": self._clock()})
