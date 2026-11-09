from __future__ import annotations

import json
from datetime import time
from pathlib import Path

import pytest
from pydantic import ValidationError

from simulator.models.config import SimConfig, load_config
from simulator.models.events import PassengerFlowEvent, VehicleStatus, VehicleTelemetryEvent

CONFIG_PATH = Path(__file__).parents[2] / "config" / "sim_config.yaml"


def telemetry(**overrides) -> dict:
    return {
        "event_id": "evt_tel_9f8a7b6c1a2b3c4d",
        "event_timestamp": "2026-11-08T08:30:10Z",
        "ingested_at": "2026-11-08T08:30:10.120Z",
        "vehicle_id": "BMTC_R1_01",
        "vehicle_name": "KA-01-F-4512",
        "route_id": "1097",
        "trip_id": "TRIP_1",
        "direction_id": 0,
        "latitude": 12.97189,
        "longitude": 77.64115,
        "speed_kmph": 26.4,
        "current_stop_id": "20985",
        "next_stop_id": "27263",
        "stop_sequence": 6,
        "delay_sec": 35,
        "vehicle_status": "IN_TRANSIT",
    } | overrides


def passenger_flow(**overrides) -> dict:
    return {
        "event_id": "evt_pax_3c4d5e6f1a2b3c4d",
        "event_timestamp": "2026-11-08T08:32:00Z",
        "ingested_at": "2026-11-08T08:32:00.085Z",
        "vehicle_id": "BMTC_R1_01",
        "route_id": "1097",
        "trip_id": "TRIP_1",
        "direction_id": 1,
        "stop_id": "20985",
        "stop_sequence": 7,
        "boarding_count": 11,
        "alighting_count": 4,
        "previous_occupancy": 45,
        "current_occupancy": 52,
        "total_capacity": 60,
        "available_capacity": 8,
        "seated_passengers": 40,
        "standing_passengers": 12,
    } | overrides


# --- Valid events ---


def test_valid_telemetry_sets_type_and_version():
    event = VehicleTelemetryEvent(**telemetry())
    assert event.event_type == "VEHICLE_TELEMETRY"
    assert event.schema_version == "1.0"
    assert event.vehicle_status is VehicleStatus.IN_TRANSIT


def test_valid_passenger_flow():
    assert PassengerFlowEvent(**passenger_flow()).current_occupancy == 52


def test_json_output_uses_the_prd_timestamp_formats():
    payload = json.loads(VehicleTelemetryEvent(**telemetry()).model_dump_json())
    assert payload["event_timestamp"] == "2026-11-08T08:30:10Z"
    assert payload["ingested_at"] == "2026-11-08T08:30:10.120Z"
    assert payload["direction_id"] == 0


def test_json_round_trip_gives_an_equal_event():
    event = PassengerFlowEvent(**passenger_flow())
    assert PassengerFlowEvent.model_validate_json(event.model_dump_json()) == event


def test_other_timezones_are_converted_to_utc():
    event = VehicleTelemetryEvent(**telemetry(event_timestamp="2026-11-08T14:00:10+05:30"))
    assert json.loads(event.model_dump_json())["event_timestamp"] == "2026-11-08T08:30:10Z"


def test_next_stop_can_be_empty_at_the_end_of_a_leg():
    assert VehicleTelemetryEvent(**telemetry(next_stop_id=None)).next_stop_id is None


def test_negative_delay_means_running_early():
    assert VehicleTelemetryEvent(**telemetry(delay_sec=-20)).delay_sec == -20


# --- Rejected telemetry ---


@pytest.mark.parametrize(
    "overrides",
    [
        {"direction_id": 2},
        {"vehicle_id": "BMTC-01"},
        {"latitude": 91.0},
        {"longitude": 181.0},
        {"speed_kmph": -1.0},
        {"stop_sequence": 0},
        {"vehicle_status": "PARKED"},
        {"event_id": "evt_pax_9f8a7b6c1a2b3c4d"},  # wrong prefix for this event type
        {"event_id": "evt_tel_9f8a7b6c"},  # too short to stay unique over a long run
        {"event_timestamp": "2026-11-08T08:30:10"},  # no timezone
        {"event_timestamp": "2026-11-08T08:30:10.500Z"},  # ticks are whole seconds
        {"schema_version": "2.0"},
        {"unexpected_field": 1},
    ],
)
def test_invalid_telemetry_is_rejected(overrides):
    with pytest.raises(ValidationError):
        VehicleTelemetryEvent(**telemetry(**overrides))


# --- Occupancy rules ---


@pytest.mark.parametrize(
    "overrides",
    [
        {"current_occupancy": 53},  # breaks O(t) = O(t-1) + B - A
        {"boarding_count": 20, "current_occupancy": 61, "available_capacity": 0, "standing_passengers": 21},
        {"previous_occupancy": 3, "boarding_count": 53, "current_occupancy": 52},  # alights 4 of 3
        {"available_capacity": 7},
        {"standing_passengers": 11},
        {"boarding_count": -1},
    ],
)
def test_inconsistent_occupancy_is_rejected(overrides):
    with pytest.raises(ValidationError):
        PassengerFlowEvent(**passenger_flow(**overrides))


def test_full_bus_is_allowed():
    event = PassengerFlowEvent(
        **passenger_flow(
            previous_occupancy=49,
            boarding_count=15,
            current_occupancy=60,
            available_capacity=0,
            seated_passengers=40,
            standing_passengers=20,
        )
    )
    assert event.available_capacity == 0


# --- Config ---


@pytest.fixture
def raw_config() -> dict:
    import yaml

    with CONFIG_PATH.open(encoding="utf-8") as handle:
        return yaml.safe_load(handle)


def test_project_config_loads_with_approved_values():
    config = load_config(CONFIG_PATH)
    assert config.simulation.seed == 42
    assert config.simulation.tick_seconds == 5
    assert [route.gtfs_route_id for route in config.routes] == ["1097", "1066", "1695"]
    assert config.fleet.buses_per_route * len(config.routes) == 30
    assert config.defects.enabled is False


def test_quoted_times_are_read_as_times():
    period = load_config(CONFIG_PATH).demand.time_periods[0]
    assert (period.start.hour, period.end.hour) == (8, 9)
    assert isinstance(period.start, time)  # YAML would read an unquoted 08:00 as a number


def test_config_paths_resolve_from_the_project_root():
    config = load_config(CONFIG_PATH)
    assert config.gtfs.raw_dir == CONFIG_PATH.parents[1] / "data" / "gtfs_raw"


def test_config_rejects_unknown_keys(raw_config):
    raw_config["fleet"]["buses_per_rout"] = 10
    with pytest.raises(ValidationError):
        SimConfig.model_validate(raw_config)


def test_config_requires_exactly_three_routes(raw_config):
    raw_config["routes"] = raw_config["routes"][:2]
    with pytest.raises(ValidationError):
        SimConfig.model_validate(raw_config)


def test_config_rejects_duplicate_routes(raw_config):
    raw_config["routes"][1]["gtfs_route_id"] = raw_config["routes"][0]["gtfs_route_id"]
    with pytest.raises(ValidationError):
        SimConfig.model_validate(raw_config)


def test_config_rejects_more_seats_than_capacity(raw_config):
    raw_config["fleet"]["seated_capacity"] = 61
    with pytest.raises(ValidationError):
        SimConfig.model_validate(raw_config)


def test_config_rejects_overlapping_time_periods(raw_config):
    periods = raw_config["demand"]["time_periods"]
    periods[1]["start"] = "08:30"  # the morning shoulder now starts inside the morning peak (08:00-09:00)
    with pytest.raises(ValidationError, match="overlap"):
        SimConfig.model_validate(raw_config)


def test_config_accepts_periods_that_touch_without_overlapping(raw_config):
    periods = raw_config["demand"]["time_periods"]
    assert periods[0]["end"] == periods[1]["start"]  # 09:00 ends one period and starts the next
    SimConfig.model_validate(raw_config)


def test_config_rejects_unsupported_speed(raw_config):
    raw_config["simulation"]["speed_multiplier"] = 3
    with pytest.raises(ValidationError):
        SimConfig.model_validate(raw_config)
