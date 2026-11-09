"""Decides whether a Kafka message is a good event, and turns good events into database rows.

Plain Python with no Spark in it, so every rule is unit-tested without a cluster. The rules are not
written a second time here: a message is good exactly when the simulator's own strict Pydantic models
(simulator/models/events.py) accept it. That covers (amendment C16): broken JSON, a missing event_id or
vehicle_id, a vehicle_id that does not match its pattern, an unknown event_type, negative counts,
occupancy above capacity, and previous + boarding - alighting not equal to current.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from pydantic import BaseModel, ValidationError

from simulator.models.events import PassengerFlowEvent, VehicleTelemetryEvent

EVENT_MODELS: dict[str, type[BaseModel]] = {
    "VEHICLE_TELEMETRY": VehicleTelemetryEvent,
    "PASSENGER_FLOW": PassengerFlowEvent,
}
TABLE_FOR_TYPE = {"VEHICLE_TELEMETRY": "vehicle_telemetry", "PASSENGER_FLOW": "passenger_flow"}
MAX_REASON_CHARS = 300


@dataclass(frozen=True)
class ValidationResult:
    valid: bool
    reason: str | None = None  # why it was rejected; None when valid
    event_type: str | None = None
    event_id: str | None = None
    event_time: datetime | None = None  # the event's own time (UTC), used by the watermark
    vehicle_id: str | None = None


def _rejected(reason: str, event_type: str | None = None) -> ValidationResult:
    return ValidationResult(valid=False, reason=reason[:MAX_REASON_CHARS], event_type=event_type)


def parse_event(raw: str) -> BaseModel:
    """The validated event model for a JSON string. Raises ValueError (or ValidationError, a ValueError) if bad."""
    payload = json.loads(raw)
    if not isinstance(payload, dict):
        raise ValueError("message is not a JSON object")
    model = EVENT_MODELS.get(payload.get("event_type"))
    if model is None:
        raise ValueError(f"unknown event_type {payload.get('event_type')!r}")
    return model.model_validate(payload)


def validate_event_json(raw: str | None) -> ValidationResult:
    """Good or bad, and if bad, why. Never raises: a bad message must not stop the stream."""
    if raw is None or not raw.strip():
        return _rejected("empty message")
    try:
        event = parse_event(raw)
    except json.JSONDecodeError as error:
        return _rejected(f"not valid JSON: {error.msg}")
    except ValidationError as error:
        first = error.errors()[0]
        where = ".".join(str(part) for part in first["loc"]) or "event"
        return _rejected(f"invalid {where}: {first['msg']}")
    except ValueError as error:
        return _rejected(str(error))
    return ValidationResult(
        valid=True, event_type=event.event_type, event_id=event.event_id,
        event_time=event.event_timestamp, vehicle_id=event.vehicle_id,
    )


def event_to_row(event: BaseModel) -> tuple[str, dict]:
    """(table name, row) for the idempotent writer. The columns match db/db_writer.TABLES exactly."""
    table = TABLE_FOR_TYPE[event.event_type]
    common = {
        "event_timestamp": event.event_timestamp, "event_id": event.event_id, "vehicle_id": event.vehicle_id,
        "route_id": event.route_id, "trip_id": event.trip_id, "direction_id": event.direction_id,
        "stop_sequence": event.stop_sequence, "ingested_at": event.ingested_at,
    }
    if table == "vehicle_telemetry":
        return table, {
            **common, "vehicle_name": event.vehicle_name, "latitude": event.latitude, "longitude": event.longitude,
            "speed_kmph": event.speed_kmph, "current_stop_id": event.current_stop_id, "next_stop_id": event.next_stop_id,
            "delay_sec": event.delay_sec, "vehicle_status": event.vehicle_status.value,
        }
    return table, {
        **common, "stop_id": event.stop_id, "boarding_count": event.boarding_count,
        "alighting_count": event.alighting_count, "previous_occupancy": event.previous_occupancy,
        "current_occupancy": event.current_occupancy, "total_capacity": event.total_capacity,
    }


def rows_from_events(events: Iterable[BaseModel]) -> dict[str, list[dict]]:
    """Group parsed events into {table: rows}. Both tables are always present, possibly empty."""
    tables: dict[str, list[dict]] = {"vehicle_telemetry": [], "passenger_flow": []}
    for event in events:
        table, row = event_to_row(event)
        tables[table].append(row)
    return tables


def rows_for_database(raw_messages: Iterable[str]) -> dict[str, list[dict]]:
    """Like rows_from_events, starting from raw JSON strings that were already validated."""
    return rows_from_events(parse_event(raw) for raw in raw_messages)
