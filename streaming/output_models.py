"""The messages the streaming job publishes to Kafka (topics occupancy-state and predictions) and their
database rows (Phase 3 PRD amendment C15). Strict like the input events: an unknown or missing field is an error,
so the job can never publish something a consumer (the API, the agent) cannot rely on.

Both messages carry source_event_id, the id of the passenger event that caused them, so any output row can be
traced back to its input. Timestamps are the EVENT time, never the wall clock (amendment C6), so a replayed batch
produces identical messages and rows.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, NonNegativeInt, PositiveInt

from simulator.models.events import DirectionId, EventTime
from simulator.models.pipeline_config import CrowdingLevel

OUTPUT_SCHEMA_VERSION = "1.0"


class OutputEvent(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["1.0"] = OUTPUT_SCHEMA_VERSION
    vehicle_id: str = Field(pattern=r"^BMTC_R[1-9]_\d{2}$")
    route_id: str
    direction_id: DirectionId
    source_event_id: str = Field(pattern=r"^evt_pax_[0-9a-f]{16}$")


class OccupancyStateEvent(OutputEvent):
    """How full a bus is right after its passenger exchange at a stop. Topic occupancy-state, key vehicle_id."""

    event_type: Literal["OCCUPANCY_STATE"] = "OCCUPANCY_STATE"
    event_timestamp: EventTime
    stop_id: str
    stop_sequence: PositiveInt
    current_occupancy: NonNegativeInt
    occupancy_pct: float = Field(ge=0, le=100)
    crowding_level: CrowdingLevel
    headway_sec: float | None = Field(ge=0)  # None: no earlier bus is known at this stop
    delay_sec: int | None  # None: passenger events carry no delay

    def to_row(self) -> dict:
        """The occupancy_state table row (columns match db/db_writer.TABLES)."""
        return {
            "event_timestamp": self.event_timestamp, "vehicle_id": self.vehicle_id, "route_id": self.route_id,
            "direction_id": self.direction_id, "stop_id": self.stop_id, "stop_sequence": self.stop_sequence,
            "current_occupancy": self.current_occupancy, "occupancy_pct": self.occupancy_pct,
            "crowding_level": self.crowding_level.value, "headway_sec": self.headway_sec, "delay_sec": self.delay_sec,
        }


class PredictionEvent(OutputEvent):
    """The predicted occupancy of a bus after the NEXT stop. Topic predictions, key vehicle_id."""

    event_type: Literal["OCCUPANCY_PREDICTION"] = "OCCUPANCY_PREDICTION"
    prediction_time: EventTime  # the event time of the stop that triggered the prediction
    current_stop_id: str
    predicted_next_stop_id: str
    predicted_occupancy_pct: float = Field(ge=0, le=100)
    predicted_crowding_level: CrowdingLevel
    model_version: str

    def to_row(self) -> dict:
        """The predictions table row."""
        return {
            "prediction_time": self.prediction_time, "vehicle_id": self.vehicle_id, "route_id": self.route_id,
            "direction_id": self.direction_id, "current_stop_id": self.current_stop_id,
            "predicted_next_stop_id": self.predicted_next_stop_id, "predicted_occupancy_pct": self.predicted_occupancy_pct,
            "predicted_crowding_level": self.predicted_crowding_level.value, "model_version": self.model_version,
        }


ALERT_ID_PATTERN = r"^alert_[0-9a-f]{16}$"


class AlertType(StrEnum):
    OVERCROWDING = "OVERCROWDING"  # a bus has just reached the crowded level
    PREDICTED_OVERCROWDING = "PREDICTED_OVERCROWDING"  # the model expects it to reach that level at the next stop


class AlertEvent(OutputEvent):
    """An overcrowding alert. Topic alerts, key route_id (so one route's alerts stay in order)."""

    event_type: Literal["TRANSIT_ALERT"] = "TRANSIT_ALERT"
    alert_id: str = Field(pattern=ALERT_ID_PATTERN)  # a hash of the source event and the alert type: replay-safe
    created_at: EventTime  # the EVENT time of the passenger event that caused it, never the wall clock
    stop_id: str  # where the bus is (OVERCROWDING) or where it is expected to be crowded (PREDICTED_OVERCROWDING)
    alert_type: AlertType
    severity: Literal["HIGH"] = "HIGH"
    occupancy_pct: float = Field(ge=0, le=100)
    predicted_occupancy_pct: float | None = Field(ge=0, le=100)
    message: str

    def to_row(self) -> dict:
        """The alerts table row (columns match db/db_writer.TABLES)."""
        return {
            "created_at": self.created_at, "alert_id": self.alert_id, "route_id": self.route_id,
            "vehicle_id": self.vehicle_id, "stop_id": self.stop_id, "alert_type": self.alert_type.value,
            "severity": self.severity, "occupancy_pct": self.occupancy_pct,
            "predicted_occupancy_pct": self.predicted_occupancy_pct, "message": self.message,
        }
