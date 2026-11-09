from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta

import pytest

from simulator.event_generator import (
    PASSENGER_FLOW,
    TELEMETRY,
    DefectInjector,
    EventGenerator,
    make_event_id,
    passenger_event,
    telemetry_event,
)
from simulator.models.config import DefectSettings
from simulator.models.events import VehicleStatus
from simulator.passenger_sim import StopResult
from simulator.vehicle_sim import BusSnapshot, StopVisit, TickResult

NOW = datetime(2026, 11, 9, 8, 30, 10, tzinfo=UTC)
WALL = datetime(2026, 11, 9, 14, 0, 0, 120000, tzinfo=UTC)


def fixed_clock() -> datetime:
    return WALL


def snapshot(status=VehicleStatus.IN_TRANSIT, next_stop="S8") -> BusSnapshot:
    return BusSnapshot(
        timestamp=NOW, vehicle_id="BMTC_R1_01", vehicle_name="KA-01-F-4500", route_id="1097", trip_id="4759",
        direction_id=1, stop_sequence=7, current_stop_id="S7", next_stop_id=next_stop,
        latitude=12.97189123, longitude=77.64115456, distance_m=1234.5, speed_kmph=26.44, delay_sec=-35,
        occupancy=20, status=status,
    )


def visit() -> StopVisit:
    return StopVisit(
        timestamp=NOW, vehicle_id="BMTC_R1_01", route_id="1097", trip_id="4759", direction_id=0,
        stop_sequence=3, stop_id="S3", previous_occupancy=42,
        passengers=StopResult(boarding=5, alighting=3, occupancy=44, seated=40, standing=4, available=16),
        dwell_sec=20,
    )


def settings(enabled=True, duplicate=0.0, late=0.0, very_late=0.0) -> DefectSettings:
    return DefectSettings(
        enabled=enabled, duplicate_rate=duplicate, late_rate=late, late_min_sec=30, late_max_sec=90,
        very_late_rate=very_late, very_late_min_sec=150, very_late_max_sec=300,
    )


def events(count: int) -> list:
    return [telemetry_event(snapshot(), make_event_id(42, TELEMETRY, i), WALL) for i in range(count)]


# --- IDs ---


def test_event_ids_match_the_schema_format():
    assert re.fullmatch(r"evt_tel_[0-9a-f]{16}", make_event_id(42, TELEMETRY, 0))
    assert re.fullmatch(r"evt_pax_[0-9a-f]{16}", make_event_id(42, PASSENGER_FLOW, 0))


def test_event_ids_repeat_for_the_same_inputs():
    assert make_event_id(42, TELEMETRY, 7) == make_event_id(42, TELEMETRY, 7)


def test_event_ids_change_with_seed_type_and_counter():
    base = make_event_id(42, TELEMETRY, 7)
    assert base != make_event_id(43, TELEMETRY, 7)
    assert base != make_event_id(42, TELEMETRY, 8)
    assert base[-16:] != make_event_id(42, PASSENGER_FLOW, 7)[-16:]


# --- Mapping ---


def test_telemetry_event_copies_the_snapshot():
    event = telemetry_event(snapshot(), make_event_id(42, TELEMETRY, 0), WALL)
    assert event.vehicle_id == "BMTC_R1_01" and event.route_id == "1097"
    assert event.direction_id == 1 and event.stop_sequence == 7
    assert event.current_stop_id == "S7" and event.next_stop_id == "S8"
    assert event.delay_sec == -35 and event.vehicle_status is VehicleStatus.IN_TRANSIT


def test_telemetry_values_are_rounded_for_readability():
    event = telemetry_event(snapshot(), make_event_id(42, TELEMETRY, 0), WALL)
    assert event.latitude == 12.971891 and event.longitude == 77.641155 and event.speed_kmph == 26.4


def test_telemetry_allows_no_next_stop_at_the_end_of_a_leg():
    event = telemetry_event(snapshot(VehicleStatus.COMPLETED, None), make_event_id(42, TELEMETRY, 0), WALL)
    assert event.next_stop_id is None


def test_passenger_event_copies_the_visit():
    event = passenger_event(visit(), 60, make_event_id(42, PASSENGER_FLOW, 0), WALL)
    assert (event.boarding_count, event.alighting_count) == (5, 3)
    assert (event.previous_occupancy, event.current_occupancy, event.available_capacity) == (42, 44, 16)
    assert (event.seated_passengers, event.standing_passengers) == (40, 4)


def test_json_keeps_event_time_and_ingestion_time_separate():
    data = json.loads(telemetry_event(snapshot(), make_event_id(42, TELEMETRY, 0), WALL).model_dump_json())
    assert data["event_timestamp"] == "2026-11-09T08:30:10Z"
    assert data["ingested_at"] == "2026-11-09T14:00:00.120Z"


# --- Generator ---


def test_generator_makes_telemetry_every_tick_and_passengers_only_at_stops():
    generator = EventGenerator(42, 60, fixed_clock)
    assert [e.event_type for e in generator.events_for(TickResult(snapshot(), None))] == [TELEMETRY]
    assert [e.event_type for e in generator.events_for(TickResult(snapshot(), visit()))] == [TELEMETRY, PASSENGER_FLOW]


def test_generator_gives_each_event_a_new_id():
    generator = EventGenerator(42, 60, fixed_clock)
    ids = [generator.events_for(TickResult(snapshot(), None))[0].event_id for _ in range(100)]
    assert len(set(ids)) == 100


# --- Defects ---


def test_defects_off_leaves_the_stream_untouched():
    injector = DefectInjector(settings(enabled=False, duplicate=1.0), 42, fixed_clock)
    batch = events(50)
    assert injector.process(batch, NOW) == batch
    assert injector.stats.events_in == 0


def test_duplicate_is_sent_twice_with_the_same_id():
    output = DefectInjector(settings(duplicate=1.0), 42, fixed_clock).process(events(1), NOW)
    assert len(output) == 2 and output[0].event_id == output[1].event_id


def test_late_event_is_held_back_and_released_within_its_window():
    injector = DefectInjector(settings(late=1.0), 42, fixed_clock)
    batch = events(1)
    assert injector.process(batch, NOW) == []
    assert injector.process([], NOW + timedelta(seconds=29)) == []
    released = []
    for second in range(30, 91):
        released += injector.process([], NOW + timedelta(seconds=second))
    assert [e.event_id for e in released] == [batch[0].event_id]


def test_late_event_keeps_its_timestamp_but_gets_a_new_ingestion_time():
    later = WALL + timedelta(minutes=1)
    injector = DefectInjector(settings(late=1.0), 42, lambda: later)
    original = events(1)[0]
    injector.process([original], NOW)
    released = injector.process([], NOW + timedelta(seconds=90))[0]
    assert released.event_timestamp == original.event_timestamp and released.ingested_at == later


def test_very_late_event_arrives_after_the_spark_watermark():
    injector = DefectInjector(settings(very_late=1.0), 42, fixed_clock)
    injector.process(events(1), NOW)
    assert injector.process([], NOW + timedelta(seconds=149)) == []
    assert len(injector.process([], NOW + timedelta(seconds=300))) == 1


def test_flush_releases_everything_in_release_order():
    injector = DefectInjector(settings(late=1.0), 42, fixed_clock)
    injector.process(events(20), NOW)
    assert len(injector.flush()) == 20
    assert injector.flush() == []


def test_each_event_gets_at_most_one_defect():
    injector = DefectInjector(settings(duplicate=0.3, late=0.3, very_late=0.3), 42, fixed_clock)
    injector.process(events(2000), NOW)
    stats = injector.stats
    assert stats.duplicates + stats.late + stats.very_late <= stats.events_in == 2000


def test_same_seed_gives_the_same_defects():
    run = []
    for _ in range(2):
        injector = DefectInjector(settings(duplicate=0.1, late=0.1), 42, fixed_clock)
        output = injector.process(events(500), NOW) + injector.flush()
        run.append([e.event_id for e in output])
    assert run[0] == run[1]


def test_invalid_rate_is_rejected_by_config():
    with pytest.raises(ValueError):
        settings(duplicate=1.5)
