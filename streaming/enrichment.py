"""Turns passenger events into occupancy states and next-stop predictions (Phase 3 PRD 2.3 and 3.4).

Plain Python, no Spark: the Spark job collects each small micro-batch into a list and hands it here, so all of
this is tested without a cluster. The features come from the same FeatureState the model was trained with
(ml/features.py), so training and production cannot disagree about what a feature means.

Memory (headway, recent net flow) lives in FeatureState on the driver. It is NOT in Spark's checkpoint, so after
a restart it is rebuilt by feeding stored passenger events through seed() (decision D2). Because FeatureState gives
the same answer when it sees an event again (amendment F5), a replayed micro-batch produces identical output.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from ml.features import FeatureState, StopVisit
from ml.model import OccupancyModel
from simulator.models.events import PassengerFlowEvent
from simulator.models.pipeline_config import CrowdingSettings
from streaming.output_models import OccupancyStateEvent, PredictionEvent

logger = logging.getLogger(__name__)

NextStops = Mapping[tuple[str, int, int], str]  # (route_id, direction_id, stop_sequence) -> stop_id


@dataclass(frozen=True)
class EnrichedBatch:
    occupancy_states: list[OccupancyStateEvent]
    predictions: list[PredictionEvent]


def visit_from_event(event: PassengerFlowEvent) -> StopVisit:
    return StopVisit(
        event_id=event.event_id, event_timestamp=event.event_timestamp, vehicle_id=event.vehicle_id,
        route_id=event.route_id, direction_id=event.direction_id, stop_id=event.stop_id,
        stop_sequence=event.stop_sequence, boarding_count=event.boarding_count, alighting_count=event.alighting_count,
        current_occupancy=event.current_occupancy, total_capacity=event.total_capacity,
    )


class Enricher:
    def __init__(self, state: FeatureState, model: OccupancyModel, next_stops: NextStops, crowding: CrowdingSettings) -> None:
        if not next_stops:
            raise ValueError("no next-stop lookup: load the GTFS reference first (python -m db.gtfs_reference)")
        self._state = state
        self._model = model
        self._next_stops = next_stops
        self._crowding = crowding

    def seed(self, visits: Iterable[StopVisit]) -> int:
        """Rebuild the memory from stored events (oldest first) without producing output. Returns how many."""
        count = 0
        for visit in visits:
            self._state.observe(visit)
            count += 1
        return count

    def process(self, visits: Sequence[StopVisit]) -> EnrichedBatch:
        """Occupancy states for every visit and predictions for those with a usable next stop.

        Visits are handled in event-time order (ties by vehicle), the same order training used.
        """
        ordered = sorted(visits, key=lambda v: (v.event_timestamp, v.vehicle_id))
        rows = [self._state.observe(visit) for visit in ordered]

        states = [
            OccupancyStateEvent(
                vehicle_id=row.vehicle_id, route_id=row.route_id, direction_id=row.direction_id, source_event_id=row.event_id,
                event_timestamp=row.event_timestamp, stop_id=row.stop_id, stop_sequence=row.stop_sequence,
                current_occupancy=visit.current_occupancy, occupancy_pct=row.current_occupancy_pct,
                crowding_level=self._crowding.level(row.current_occupancy_pct), headway_sec=row.headway_sec, delay_sec=None,
            )
            for row, visit in zip(rows, ordered)
        ]

        candidates = []
        for row in rows:
            if not row.predictable:
                continue
            next_stop = self._next_stops.get((row.route_id, row.direction_id, row.stop_sequence + 1))
            if next_stop is None:
                logger.error("no stop %d on route %s direction %d in the GTFS reference; prediction skipped",
                             row.stop_sequence + 1, row.route_id, row.direction_id)
                continue
            candidates.append((row, next_stop))
        predicted = self._model.predict([row.vector() for row, _ in candidates]) if candidates else []

        predictions = [
            PredictionEvent(
                vehicle_id=row.vehicle_id, route_id=row.route_id, direction_id=row.direction_id, source_event_id=row.event_id,
                prediction_time=row.event_timestamp, current_stop_id=row.stop_id, predicted_next_stop_id=next_stop,
                predicted_occupancy_pct=pct, predicted_crowding_level=self._crowding.level(pct), model_version=self._model.version,
            )
            for (row, next_stop), pct in zip(candidates, predicted)
        ]
        return EnrichedBatch(states, predictions)
