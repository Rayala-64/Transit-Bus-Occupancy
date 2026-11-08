"""Pydantic schemas for the events the simulator publishes.

Field names follow Phase 1 PRD section 5, plus direction_id (amendment A6). The
Spark output events (occupancy-state, predictions, alerts) belong to Phase 3.
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    NonNegativeInt,
    PlainSerializer,
    PositiveInt,
    model_validator,
)

SCHEMA_VERSION = "1.0"


class VehicleStatus(StrEnum):
    IN_TRANSIT = "IN_TRANSIT"
    AT_STOP = "AT_STOP"
    COMPLETED = "COMPLETED"


def _to_utc(value: datetime) -> datetime:
    return value.astimezone(UTC)


def _require_whole_second(value: datetime) -> datetime:
    if value.microsecond:
        raise ValueError("event_timestamp must be a whole second (simulation ticks are)")
    return value


def _format_seconds(value: datetime) -> str:
    return value.isoformat(timespec="seconds").replace("+00:00", "Z")


def _format_millis(value: datetime) -> str:
    return value.isoformat(timespec="milliseconds").replace("+00:00", "Z")


EventTime = Annotated[
    AwareDatetime,
    AfterValidator(_to_utc),
    AfterValidator(_require_whole_second),
    PlainSerializer(_format_seconds, return_type=str),
]
WallClockTime = Annotated[
    AwareDatetime,
    AfterValidator(_to_utc),
    PlainSerializer(_format_millis, return_type=str),
]
DirectionId = Literal[0, 1]


class BaseEvent(BaseModel):
    """Fields shared by every event, separating event time from ingestion time."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    event_id: str
    schema_version: Literal["1.0"] = SCHEMA_VERSION
    event_timestamp: EventTime
    ingested_at: WallClockTime
    vehicle_id: str = Field(pattern=r"^BMTC_R[1-9]_\d{2}$")
    route_id: str
    trip_id: str
    direction_id: DirectionId
    stop_sequence: PositiveInt


class VehicleTelemetryEvent(BaseEvent):
    event_id: str = Field(pattern=r"^evt_tel_[0-9a-f]{16}$")
    event_type: Literal["VEHICLE_TELEMETRY"] = "VEHICLE_TELEMETRY"
    vehicle_name: str
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    speed_kmph: float = Field(ge=0)
    current_stop_id: str
    next_stop_id: str | None  # None once the bus is at the last stop of its leg
    delay_sec: int  # negative means the bus is running early
    vehicle_status: VehicleStatus


class PassengerFlowEvent(BaseEvent):
    event_id: str = Field(pattern=r"^evt_pax_[0-9a-f]{16}$")
    event_type: Literal["PASSENGER_FLOW"] = "PASSENGER_FLOW"
    stop_id: str
    boarding_count: NonNegativeInt
    alighting_count: NonNegativeInt
    previous_occupancy: NonNegativeInt
    current_occupancy: NonNegativeInt
    total_capacity: PositiveInt
    available_capacity: NonNegativeInt
    seated_passengers: NonNegativeInt
    standing_passengers: NonNegativeInt

    @model_validator(mode="after")
    def occupancy_is_consistent(self) -> PassengerFlowEvent:
        expected = self.previous_occupancy + self.boarding_count - self.alighting_count
        if self.alighting_count > self.previous_occupancy:
            raise ValueError("alighting_count cannot exceed previous_occupancy")
        if self.current_occupancy != expected:
            raise ValueError("current_occupancy must equal previous + boarding - alighting")
        if self.current_occupancy > self.total_capacity:
            raise ValueError("current_occupancy cannot exceed total_capacity")
        if self.available_capacity != self.total_capacity - self.current_occupancy:
            raise ValueError("available_capacity must equal total_capacity - current_occupancy")
        if self.seated_passengers + self.standing_passengers != self.current_occupancy:
            raise ValueError("seated + standing must equal current_occupancy")
        return self
