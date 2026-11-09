"""Which Kafka messages are good, why bad ones are rejected, and how good ones become database rows."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from db.db_writer import TABLES, prepare_rows
from simulator.models.events import PassengerFlowEvent
from streaming.validation import event_to_row, parse_event, rows_for_database, validate_event_json
from tests.kafka.conftest import make_event  # a valid telemetry event

T0 = datetime(2026, 11, 9, 8, 0, tzinfo=UTC)


def passenger(number=1, vehicle="BMTC_R1_01", previous=8, boarding=3, alighting=1) -> PassengerFlowEvent:
    current = previous + boarding - alighting
    return PassengerFlowEvent(
        event_id=f"evt_pax_{number:016x}", event_timestamp=T0.replace(second=number % 60), ingested_at=T0,
        vehicle_id=vehicle, route_id="1097", trip_id="4759", direction_id=0, stop_sequence=7, stop_id="S7",
        boarding_count=boarding, alighting_count=alighting, previous_occupancy=previous, current_occupancy=current,
        total_capacity=60, available_capacity=60 - current, seated_passengers=min(current, 40),
        standing_passengers=max(0, current - 40),
    )


def as_dict(event) -> dict:
    return json.loads(event.model_dump_json())


# --- good messages ---


def test_a_good_passenger_event_is_valid_and_reports_its_identity():
    result = validate_event_json(passenger(5).model_dump_json())
    assert result.valid and result.reason is None
    assert (result.event_type, result.event_id, result.vehicle_id) == ("PASSENGER_FLOW", "evt_pax_0000000000000005", "BMTC_R1_01")
    assert result.event_time == T0.replace(second=5)


def test_a_good_telemetry_event_is_valid():
    result = validate_event_json(make_event("BMTC_R2_03", 4).model_dump_json())
    assert result.valid and result.event_type == "VEHICLE_TELEMETRY" and result.vehicle_id == "BMTC_R2_03"


# --- bad messages: each one is rejected with a readable reason, and nothing raises ---


@pytest.mark.parametrize("raw, expected", [
    (None, "empty message"),
    ("", "empty message"),
    ("   ", "empty message"),
    ("{broken", "not valid JSON"),
    ("[1, 2, 3]", "not a JSON object"),
    ('"just a string"', "not a JSON object"),
    ('{"event_type": "SOMETHING_ELSE"}', "unknown event_type"),
    ("{}", "unknown event_type"),
])
def test_unreadable_or_unknown_messages_are_rejected(raw, expected):
    result = validate_event_json(raw)
    assert not result.valid and expected in result.reason


def mutate(event, **changes) -> str:
    return json.dumps({**as_dict(event), **changes})


@pytest.mark.parametrize("changes, expected_field", [
    ({"current_occupancy": -1}, "current_occupancy"),  # TC-S01: the negative-occupancy event
    ({"boarding_count": -2}, "boarding_count"),
    ({"vehicle_id": "BUS_1"}, "vehicle_id"),
    ({"event_id": "not_an_event_id"}, "event_id"),
    ({"direction_id": 2}, "direction_id"),
    ({"unexpected_field": 1}, "unexpected_field"),
    ({"event_timestamp": "yesterday"}, "event_timestamp"),
])
def test_events_that_break_the_schema_are_rejected_with_the_field_name(changes, expected_field):
    result = validate_event_json(mutate(passenger(), **changes))
    assert not result.valid and expected_field in result.reason


def test_a_missing_event_id_is_rejected():
    data = as_dict(passenger())
    del data["event_id"]
    result = validate_event_json(json.dumps(data))
    assert not result.valid and "event_id" in result.reason


def test_occupancy_arithmetic_that_does_not_add_up_is_rejected():
    result = validate_event_json(mutate(passenger(previous=8, boarding=3, alighting=1), current_occupancy=20))
    assert not result.valid and "previous + boarding - alighting" in result.reason


def test_more_passengers_than_capacity_is_rejected():
    event = passenger(previous=58, boarding=0, alighting=0)
    result = validate_event_json(mutate(event, previous_occupancy=70, current_occupancy=70, available_capacity=0,
                                        seated_passengers=40, standing_passengers=30))
    assert not result.valid and "capacity" in result.reason


def test_a_rejected_message_has_no_event_time_so_it_cannot_move_the_watermark():
    result = validate_event_json(mutate(passenger(), current_occupancy=-1))
    assert result.event_time is None and result.event_id is None


def test_a_very_long_error_is_cut_short():
    assert len(validate_event_json("{" + "x" * 5000).reason) <= 300


# --- turning good messages into database rows ---


def test_rows_have_exactly_the_columns_of_their_table():
    for event in (passenger(), make_event("BMTC_R1_01", 1)):
        table, row = event_to_row(event)
        assert set(row) == set(TABLES[table].columns)
        assert len(prepare_rows(TABLES[table], [row])) == 1


def test_a_passenger_row_carries_the_event_values():
    table, row = event_to_row(passenger(3, boarding=4, alighting=2, previous=10))
    assert table == "passenger_flow"
    assert (row["boarding_count"], row["alighting_count"], row["previous_occupancy"], row["current_occupancy"]) == (4, 2, 10, 12)
    assert row["event_timestamp"] == T0.replace(second=3) and row["total_capacity"] == 60


def test_a_telemetry_row_stores_the_status_as_plain_text():
    table, row = event_to_row(make_event("BMTC_R1_01", 1))
    assert table == "vehicle_telemetry" and row["vehicle_status"] == "IN_TRANSIT" and row["next_stop_id"] == "S4"


def test_rows_for_database_groups_by_table_and_keeps_both_tables():
    raw = [passenger(1).model_dump_json(), make_event("BMTC_R1_01", 1).model_dump_json(), passenger(2).model_dump_json()]
    tables = rows_for_database(raw)
    assert len(tables["passenger_flow"]) == 2 and len(tables["vehicle_telemetry"]) == 1
    assert rows_for_database([]) == {"vehicle_telemetry": [], "passenger_flow": []}


def test_parse_event_raises_for_a_bad_message():
    with pytest.raises(ValueError):
        parse_event("{broken")
