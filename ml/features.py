"""The one place where model features are computed (Phase 3 PRD 3.2 and amendments C1, C2, C3, C11, C12).

Training and the Spark job both import THIS module, so a feature can never mean one thing in
training and another in production ("train/serve skew").

How it works
------------
A bus finishes its passenger exchange at stop s and we see one PASSENGER_FLOW event (a StopVisit).
FeatureState.observe(visit) turns that visit into a FeatureRow using only information up to and
including stop s. The label is the occupancy % the same bus has after stop s+1 (a later event), which
is attached separately by training_examples(), never by observe().

State is kept in memory:
  * per bus and direction: the net passenger change (boarding - alighting) of its last stops;
  * per stop: the times earlier buses visited it (for headway).
Spark restores this state after a restart by feeding the last few hours of stored visits through
observe() again, so nothing here needs its own storage.

observe() is REPLAY-SAFE: observing the same visit again, even after newer visits were seen, gives
the identical row. This matters because Spark can replay a micro-batch after a crash.
"""

from __future__ import annotations

import bisect
import csv
import math
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, tzinfo
from pathlib import Path
from typing import Any

# The order of these names is the order of the model's input columns. Never reorder without retraining.
FEATURE_COLUMNS: tuple[str, ...] = (
    "current_occupancy_pct",
    "current_stop_boarding",
    "current_stop_alighting",
    "headway_sec",
    "hour_of_day",
    "stop_sequence",
    "recent_net_flow",
    "stop_fraction",
)

NET_FLOW_STOPS = 3  # the current stop and the 2 before it
# A net-flow entry older than this is ignored. It guards against mixing in an earlier trip's numbers
# when some events are missing. Stops are about 2-3 minutes apart, so 3 stops is about 8 minutes.
NET_FLOW_MAX_AGE_SEC = 900
# How long a bus's recent stops are remembered, counted back from its newest event. This sets how far behind the
# newest event a visit can be replayed and still get the identical row: retention - max age = 45 minutes. A
# micro-batch is at most 5,000 messages (about 14 minutes of event time), so a replayed batch is well inside it.
NET_FLOW_RETENTION_SEC = 3600
HEADWAY_HISTORY_PER_STOP = 50  # recent visits remembered per (route, direction, stop)

LegLengths = Mapping[tuple[str, int], int]  # (route_id, direction_id) -> number of stops


@dataclass(frozen=True)
class StopVisit:
    """One PASSENGER_FLOW event, reduced to what the features need."""

    event_id: str
    event_timestamp: datetime  # timezone-aware
    vehicle_id: str
    route_id: str
    direction_id: int
    stop_id: str
    stop_sequence: int
    boarding_count: int
    alighting_count: int
    current_occupancy: int
    total_capacity: int

    @classmethod
    def from_mapping(cls, row: Mapping[str, Any]) -> StopVisit:
        """Build from an event dict or a Spark row. event_timestamp may be a datetime or an ISO string."""
        stamp = row["event_timestamp"]
        if isinstance(stamp, str):
            stamp = datetime.fromisoformat(stamp)
        return cls(
            event_id=row["event_id"], event_timestamp=stamp, vehicle_id=row["vehicle_id"], route_id=row["route_id"],
            direction_id=int(row["direction_id"]), stop_id=row["stop_id"], stop_sequence=int(row["stop_sequence"]),
            boarding_count=int(row["boarding_count"]), alighting_count=int(row["alighting_count"]),
            current_occupancy=int(row["current_occupancy"]), total_capacity=int(row["total_capacity"]),
        )


@dataclass(frozen=True)
class FeatureRow:
    """The features for one visit, plus enough identity to trace it back."""

    event_id: str
    event_timestamp: datetime
    vehicle_id: str
    route_id: str
    direction_id: int
    stop_id: str
    stop_sequence: int
    num_stops: int
    predictable: bool  # False when stop s+1 is the last stop: the bus empties there (C3)
    current_occupancy_pct: float
    current_stop_boarding: int
    current_stop_alighting: int
    headway_sec: float | None  # None: no earlier bus is known at this stop (C11)
    hour_of_day: int
    recent_net_flow: int
    stop_fraction: float  # stop_sequence / num_stops: how far along the leg (legs have 36-46 stops)

    def vector(self) -> list[float]:
        """Feature values in FEATURE_COLUMNS order. A missing headway becomes NaN, which LightGBM accepts."""
        values = {
            "current_occupancy_pct": self.current_occupancy_pct,
            "current_stop_boarding": self.current_stop_boarding,
            "current_stop_alighting": self.current_stop_alighting,
            "headway_sec": math.nan if self.headway_sec is None else self.headway_sec,
            "hour_of_day": self.hour_of_day,
            "stop_sequence": self.stop_sequence,
            "recent_net_flow": self.recent_net_flow,
            "stop_fraction": self.stop_fraction,
        }
        return [float(values[name]) for name in FEATURE_COLUMNS]


@dataclass(frozen=True)
class TrainingExample:
    features: FeatureRow
    target_occupancy_pct: float  # occupancy % after the same bus's exchange at stop s+1


def load_leg_lengths(processed_dir: str | Path) -> dict[tuple[str, int], int]:
    """Stops per (route_id, direction_id), read from data/gtfs_processed/trips.csv."""
    with (Path(processed_dir) / "trips.csv").open(encoding="utf-8", newline="") as handle:
        return {(r["route_id"], int(r["direction_id"])): int(r["num_stops"]) for r in csv.DictReader(handle)}


class FeatureState:
    """Turns stop visits into feature rows, remembering just enough of the past."""

    def __init__(self, leg_lengths: LegLengths, *, service_timezone: tzinfo | None = None) -> None:
        # Offline training already uses service hours. Live events arrive in UTC.
        self._service_timezone = service_timezone
        self._leg_lengths = dict(leg_lengths)
        # (vehicle, direction) -> {stop_sequence: (time, boarding - alighting)}
        self._net_flow: dict[tuple[str, int], dict[int, tuple[datetime, int]]] = defaultdict(dict)
        # (route, direction, stop) -> sorted [(time, vehicle)]
        self._stop_visits: dict[tuple[str, int, str], list[tuple[datetime, str]]] = defaultdict(list)

    def can_observe(self, visit: StopVisit) -> bool:
        """False for a visit on a leg we know nothing about, or at a stop number outside the leg."""
        num_stops = self._leg_lengths.get((visit.route_id, visit.direction_id))
        return num_stops is not None and 1 <= visit.stop_sequence <= num_stops

    def observe(self, visit: StopVisit) -> FeatureRow:
        """Features for this visit, then remember it. Uses only the past: nothing after this visit's time."""
        num_stops = self._leg_lengths.get((visit.route_id, visit.direction_id))
        if num_stops is None:
            raise ValueError(f"unknown leg: route {visit.route_id!r}, direction {visit.direction_id}")
        if not 1 <= visit.stop_sequence <= num_stops:
            raise ValueError(f"stop_sequence {visit.stop_sequence} is outside 1..{num_stops} for {visit.route_id}")

        local_time = visit.event_timestamp
        if self._service_timezone is not None:
            local_time = local_time.astimezone(self._service_timezone)
        net = visit.boarding_count - visit.alighting_count
        row = FeatureRow(
            event_id=visit.event_id, event_timestamp=visit.event_timestamp, vehicle_id=visit.vehicle_id,
            route_id=visit.route_id, direction_id=visit.direction_id, stop_id=visit.stop_id,
            stop_sequence=visit.stop_sequence, num_stops=num_stops,
            predictable=visit.stop_sequence <= num_stops - 2,
            current_occupancy_pct=100.0 * visit.current_occupancy / visit.total_capacity,
            current_stop_boarding=visit.boarding_count, current_stop_alighting=visit.alighting_count,
            headway_sec=self._headway(visit), hour_of_day=local_time.hour,
            recent_net_flow=net + self._earlier_net_flow(visit),
            stop_fraction=visit.stop_sequence / num_stops,
        )
        self._remember(visit, net)
        return row

    # --- headway: seconds since the previous DIFFERENT bus was at this stop ---

    def _headway(self, visit: StopVisit) -> float | None:
        history = self._stop_visits[(visit.route_id, visit.direction_id, visit.stop_id)]
        position = bisect.bisect_left(history, (visit.event_timestamp, visit.vehicle_id))
        for when, vehicle in reversed(history[:position]):  # visits that sort before this one
            if vehicle != visit.vehicle_id:
                return (visit.event_timestamp - when).total_seconds()
        return None

    # --- recent net flow: this stop plus the 2 stops before it, same bus and direction ---

    def _earlier_net_flow(self, visit: StopVisit) -> int:
        entries = self._net_flow[(visit.vehicle_id, visit.direction_id)]
        total = 0
        for sequence in range(visit.stop_sequence - NET_FLOW_STOPS + 1, visit.stop_sequence):
            entry = entries.get(sequence)
            if entry is None:
                continue
            when, net = entry
            age = (visit.event_timestamp - when).total_seconds()
            if 0 < age <= NET_FLOW_MAX_AGE_SEC:  # strictly earlier, and not from some other trip
                total += net
        return total

    def _remember(self, visit: StopVisit, net: int) -> None:
        history = self._stop_visits[(visit.route_id, visit.direction_id, visit.stop_id)]
        entry = (visit.event_timestamp, visit.vehicle_id)
        position = bisect.bisect_left(history, entry)
        if position == len(history) or history[position] != entry:
            history.insert(position, entry)
            del history[:-HEADWAY_HISTORY_PER_STOP]

        entries = self._net_flow[(visit.vehicle_id, visit.direction_id)]
        stored = entries.get(visit.stop_sequence)
        if stored is None or stored[0] <= visit.event_timestamp:  # an old replay never overwrites newer data
            entries[visit.stop_sequence] = (visit.event_timestamp, net)
        # Forget entries by TIME, not by stop number: after a bus finishes a leg its stop numbers start again
        # at 1, so "far behind the highest stop number" would wrongly delete the new trip's entries.
        newest = max(when for when, _ in entries.values())
        for sequence in [s for s, (when, _) in entries.items() if (newest - when).total_seconds() > NET_FLOW_RETENTION_SEC]:
            del entries[sequence]


def training_examples(visits: Iterable[StopVisit], leg_lengths: LegLengths) -> list[TrainingExample]:
    """Features plus label for every visit that has a usable next stop.

    The label is paired by VEHICLE (amendment C2): the same bus's next event, accepted only if it is
    in the same direction at stop_sequence + 1. A gap in the events means no label, so no example.
    Visits are processed in time order, exactly like the streaming job does, so the features match.
    """
    ordered = sorted(visits, key=lambda v: (v.event_timestamp, v.vehicle_id))
    state = FeatureState(leg_lengths)
    seen: set[tuple[str, datetime]] = set()
    rows: list[FeatureRow] = []
    for visit in ordered:
        if (visit.vehicle_id, visit.event_timestamp) in seen:  # a duplicate delivery of the same event
            continue
        seen.add((visit.vehicle_id, visit.event_timestamp))
        rows.append(state.observe(visit))

    by_vehicle: dict[str, list[FeatureRow]] = defaultdict(list)
    for row in rows:
        by_vehicle[row.vehicle_id].append(row)
    examples = []
    for vehicle_rows in by_vehicle.values():
        for current, following in zip(vehicle_rows, vehicle_rows[1:]):
            same_leg = following.direction_id == current.direction_id and following.route_id == current.route_id
            if current.predictable and same_leg and following.stop_sequence == current.stop_sequence + 1:
                examples.append(TrainingExample(current, following.current_occupancy_pct))
    examples.sort(key=lambda e: (e.features.event_timestamp, e.features.vehicle_id))
    return examples


def feature_matrix(examples: Sequence[TrainingExample]) -> tuple[list[list[float]], list[float]]:
    """(X, y) in FEATURE_COLUMNS order, ready for LightGBM."""
    return [e.features.vector() for e in examples], [e.target_occupancy_pct for e in examples]
