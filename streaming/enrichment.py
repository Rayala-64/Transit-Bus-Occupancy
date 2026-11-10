"""Turns passenger events into occupancy states and next-stop predictions (Phase 3 PRD 2.3 and 3.4).

Plain Python, no Spark: the Spark job collects each small micro-batch into a list and hands it here, so all of
this is tested without a cluster. The features come from the same FeatureState the model was trained with
(ml/features.py), so training and production cannot disagree about what a feature means.

Memory (headway, recent net flow) lives in FeatureState on the driver. It is NOT in Spark's checkpoint, so after
a restart it is rebuilt by feeding stored passenger events through seed() (decision D2). Because FeatureState gives
the same answer when it sees an event again (amendment F5), a replayed micro-batch produces identical output.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from ml.features import FeatureState, StopVisit
from ml.model import OccupancyModel
from simulator.models.events import PassengerFlowEvent
from simulator.models.pipeline_config import CrowdingSettings
from streaming.output_models import AlertEvent, AlertType, OccupancyStateEvent, PredictionEvent

logger = logging.getLogger(__name__)

NextStops = Mapping[tuple[str, int, int], str]  # (route_id, direction_id, stop_sequence) -> stop_id


@dataclass(frozen=True)
class EnrichedBatch:
    occupancy_states: list[OccupancyStateEvent]
    predictions: list[PredictionEvent]
    alerts: list[AlertEvent]


def make_alert_id(source_event_id: str, alert_type: AlertType) -> str:
    """The same event and type always give the same id, so a replayed batch cannot create a second alert."""
    return "alert_" + hashlib.sha1(f"{source_event_id}|{alert_type.value}".encode()).hexdigest()[:16]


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
        """Occupancy states for every visit, predictions for those with a usable next stop, and overcrowding alerts.

        Visits are handled in event-time order (ties by vehicle), the same order training used. A visit on a route
        the GTFS reference does not know is not enriched (no state, no prediction) and is reported in the log; it can
        still raise a current-occupancy alert, which needs nothing but the event itself.
        """
        ordered = sorted(visits, key=lambda v: (v.event_timestamp, v.vehicle_id))
        known = [v for v in ordered if self._state.can_observe(v)]
        for visit in ordered:
            if not self._state.can_observe(visit):
                logger.warning("event %s: route %s direction %d stop %d is not in the GTFS reference; not enriched",
                               visit.event_id, visit.route_id, visit.direction_id, visit.stop_sequence)
        rows = [self._state.observe(visit) for visit in known]
        visits_by_event = {v.event_id: v for v in known}

        states = [
            OccupancyStateEvent(
                vehicle_id=row.vehicle_id, route_id=row.route_id, direction_id=row.direction_id, source_event_id=row.event_id,
                event_timestamp=row.event_timestamp, stop_id=row.stop_id, stop_sequence=row.stop_sequence,
                current_occupancy=visit.current_occupancy, occupancy_pct=row.current_occupancy_pct,
                crowding_level=self._crowding.level(row.current_occupancy_pct), headway_sec=row.headway_sec, delay_sec=None,
            )
            for row, visit in zip(rows, known)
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
        return EnrichedBatch(states, predictions, self._alerts(ordered, predictions, visits_by_event))

    def _alerts(self, ordered: Sequence[StopVisit], predictions: Sequence[PredictionEvent], known: Mapping[str, StopVisit]) -> list[AlertEvent]:
        """Alert when a bus CROSSES the high level (not at every stop while it stays full; amendment C17).

        OVERCROWDING: the occupancy before this stop was below the high level and after it is at or above it.
        PREDICTED_OVERCROWDING: the model expects the high level at the next stop and the bus is below it now.
        """
        threshold = self._crowding.high_from_pct
        alerts = []
        for visit in ordered:
            before = 100.0 * (visit.current_occupancy - visit.boarding_count + visit.alighting_count) / visit.total_capacity
            now = 100.0 * visit.current_occupancy / visit.total_capacity
            if before < threshold <= now:
                alerts.append(AlertEvent(
                    vehicle_id=visit.vehicle_id, route_id=visit.route_id, direction_id=visit.direction_id,
                    source_event_id=visit.event_id, alert_id=make_alert_id(visit.event_id, AlertType.OVERCROWDING),
                    created_at=visit.event_timestamp, stop_id=visit.stop_id, alert_type=AlertType.OVERCROWDING,
                    occupancy_pct=now, predicted_occupancy_pct=None,
                    message=f"Bus {visit.vehicle_id} on route {visit.route_id} reached {now:.0f}% occupancy at stop {visit.stop_id}",
                ))
        for prediction in predictions:
            visit = known[prediction.source_event_id]
            now = 100.0 * visit.current_occupancy / visit.total_capacity
            if prediction.predicted_occupancy_pct >= threshold > now:
                alerts.append(AlertEvent(
                    vehicle_id=visit.vehicle_id, route_id=visit.route_id, direction_id=visit.direction_id,
                    source_event_id=visit.event_id, alert_id=make_alert_id(visit.event_id, AlertType.PREDICTED_OVERCROWDING),
                    created_at=visit.event_timestamp, stop_id=prediction.predicted_next_stop_id,
                    alert_type=AlertType.PREDICTED_OVERCROWDING, occupancy_pct=now,
                    predicted_occupancy_pct=prediction.predicted_occupancy_pct,
                    message=(f"Bus {visit.vehicle_id} on route {visit.route_id} is predicted to reach "
                             f"{prediction.predicted_occupancy_pct:.0f}% occupancy at stop {prediction.predicted_next_stop_id}"),
                ))
        return sorted(alerts, key=lambda a: (a.created_at, a.vehicle_id, a.alert_type.value))
