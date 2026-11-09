"""The messages published to Kafka: strict fields, readable JSON, and rows that match the database tables."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from db.db_writer import TABLES, prepare_rows
from simulator.models.pipeline_config import CrowdingLevel
from streaming.output_models import OccupancyStateEvent, PredictionEvent

T0 = datetime(2026, 11, 9, 8, 30, tzinfo=UTC)


def state(**changes) -> OccupancyStateEvent:
    base = dict(vehicle_id="BMTC_R1_01", route_id="1097", direction_id=0, source_event_id="evt_pax_0123456789abcdef",
                event_timestamp=T0, stop_id="S7", stop_sequence=7, current_occupancy=30, occupancy_pct=50.0,
                crowding_level=CrowdingLevel.MODERATE, headway_sec=240.0, delay_sec=None)
    return OccupancyStateEvent(**{**base, **changes})


def prediction(**changes) -> PredictionEvent:
    base = dict(vehicle_id="BMTC_R1_01", route_id="1097", direction_id=0, source_event_id="evt_pax_0123456789abcdef",
                prediction_time=T0, current_stop_id="S7", predicted_next_stop_id="S8", predicted_occupancy_pct=57.5,
                predicted_crowding_level=CrowdingLevel.MODERATE, model_version="lgbm_occupancy_v1")
    return PredictionEvent(**{**base, **changes})


def test_json_uses_readable_times_and_the_event_type():
    data = json.loads(state().model_dump_json())
    assert data["event_timestamp"] == "2026-11-09T08:30:00Z" and data["event_type"] == "OCCUPANCY_STATE"
    assert data["crowding_level"] == "MODERATE" and data["schema_version"] == "1.0"
    assert json.loads(prediction().model_dump_json())["event_type"] == "OCCUPANCY_PREDICTION"


def test_a_message_survives_a_trip_through_json():
    assert OccupancyStateEvent.model_validate_json(state().model_dump_json()) == state()
    assert PredictionEvent.model_validate_json(prediction().model_dump_json()) == prediction()


@pytest.mark.parametrize("make, changes", [
    (state, {"vehicle_id": "BUS_1"}),
    (state, {"occupancy_pct": 101}),
    (state, {"occupancy_pct": -1}),
    (state, {"headway_sec": -5}),
    (state, {"crowding_level": "CRITICAL"}),  # the removed fourth level
    (state, {"direction_id": 2}),
    (state, {"source_event_id": "evt_tel_0123456789abcdef"}),
    (state, {"unexpected": 1}),
    (prediction, {"predicted_occupancy_pct": 100.5}),
    (prediction, {"predicted_crowding_level": "CRITICAL"}),
    (prediction, {"unexpected": 1}),
])
def test_bad_values_are_rejected(make, changes):
    with pytest.raises(ValidationError):
        make(**changes)


def test_missing_headway_and_delay_are_allowed():
    event = state(headway_sec=None, delay_sec=None)
    assert event.headway_sec is None and event.to_row()["delay_sec"] is None


def test_rows_have_exactly_the_columns_of_their_tables():
    for table, event in (("occupancy_state", state()), ("predictions", prediction())):
        row = event.to_row()
        assert set(row) == set(TABLES[table].columns)
        assert len(prepare_rows(TABLES[table], [row])) == 1


def test_the_rows_carry_the_message_values():
    row = state().to_row()
    assert row["crowding_level"] == "MODERATE" and row["event_timestamp"] == T0 and row["current_occupancy"] == 30
    row = prediction().to_row()
    assert row["predicted_next_stop_id"] == "S8" and row["prediction_time"] == T0 and row["model_version"] == "lgbm_occupancy_v1"


def test_messages_cannot_be_changed_after_creation():
    with pytest.raises(ValidationError):
        state().occupancy_pct = 99.0
