"""TC-S01 and TC-S02: the real Spark job, in Docker, reading real Kafka topics and writing real TimescaleDB tables.

Each test takes a few minutes: Spark starts a JVM, resolves the Kafka connector from its cache and runs the job.
Run only these with:  pytest tests/spark -v        Skip them with:  pytest -m "not spark"
"""

from __future__ import annotations

import json
import re

import pytest

from db.gtfs_reference import next_stop_lookup
from db.queries import recent_passenger_visits
from ml.features import FeatureState, StopVisit
from ml.model import OccupancyModel
from simulator.kafka_publisher import KafkaPublisher
from simulator.models.pipeline_config import load_pipeline_config
from streaming.enrichment import Enricher, visit_from_event
from streaming.output_models import OccupancyStateEvent, PredictionEvent
from tests.kafka.conftest import read_topic
from tests.spark.conftest import (
    make_passenger_event as make_test_event,
    make_stop_event,
    passenger_rows,
    read_quarantine,
    run_job,
    send_raw,
    topic_prefix,
)


def messages_received_by_the_database_step(result) -> int:
    """How many messages reached the database step, from the job's own log. The database's unique key would
    hide a broken Spark deduplication (it also collapses repeats), so we check what Spark passed on."""
    return sum(int(n) for n in re.findall(r"received (\d+) messages", result.stderr))


def topics_of(settings) -> tuple[str, str]:
    return settings.topic_for_event("VEHICLE_TELEMETRY").name, settings.topic_for_event("PASSENGER_FLOW").name


def test_tc_s01_bad_messages_are_quarantined_and_the_job_keeps_running(scratch_settings, real_db, run_dir):
    telemetry_topic, passenger_topic = topics_of(scratch_settings)
    good = [make_test_event(n, f"BMTC_R9_{n:02d}", 5 * n) for n in range(1, 6)]
    negative = json.loads(make_test_event(99, "BMTC_R9_09", 600).model_dump_json())
    negative["current_occupancy"] = -1  # a negative-occupancy event

    publisher = KafkaPublisher(scratch_settings)
    for event in good[:3]:
        publisher.publish(event)
    publisher.close()
    send_raw(scratch_settings.bootstrap_servers, passenger_topic, [("BMTC_R9_09", "{this is not json"), ("BMTC_R9_09", json.dumps(negative))])
    publisher = KafkaPublisher(scratch_settings)
    for event in good[3:]:  # good events AFTER the bad ones: the job must not have stopped
        publisher.publish(event)
    publisher.close()

    result = run_job(scratch_settings, run_dir)
    assert result.returncode == 0, result.stdout[-1500:] + result.stderr[-2500:]

    quarantined = read_quarantine(run_dir)
    assert len(quarantined) == 2
    reasons = sorted(record["reason"] for record in quarantined)
    assert any("not valid JSON" in r for r in reasons) and any("current_occupancy" in r for r in reasons)
    assert all(record["topic"] == passenger_topic and record["value"] for record in quarantined)

    assert [row[0] for row in passenger_rows(real_db)] == [e.event_id for e in good]  # all 5 good events stored


def test_tc_s02_duplicates_are_dropped_and_late_events_inside_the_watermark_are_kept(scratch_settings, real_db, run_dir):
    on_time = [make_test_event(n, f"BMTC_R9_{n % 10 + 1:02d}", 5 * n) for n in range(95)]  # 95 distinct events
    newest = 5 * 94
    late = [make_test_event(500 + n, f"BMTC_R9_{21 + n}", newest - 60) for n in range(5)]  # 60 s behind the newest
    duplicates = on_time[10:20]  # the same 10 events delivered a second time

    publisher = KafkaPublisher(scratch_settings)
    for event in [*on_time, *late, *duplicates]:
        publisher.publish(event)
    summary = publisher.close()
    assert summary.sent == 110 and summary.unique_events == 100  # Kafka really holds the 10 duplicates

    result = run_job(scratch_settings, run_dir)
    assert result.returncode == 0, result.stdout[-1500:] + result.stderr[-2500:]

    assert messages_received_by_the_database_step(result) == 100  # Spark itself dropped the 10 repeats (110 -> 100)
    rows = passenger_rows(real_db)
    stored_ids = [row[0] for row in rows]
    assert len(rows) == 100 and len(set(stored_ids)) == 100  # exactly the 100 distinct events
    assert {e.event_id for e in late} <= set(stored_ids)  # the 60-second-late events are included
    assert read_quarantine(run_dir) == []  # nothing here is malformed


def test_events_older_than_the_watermark_are_dropped_on_a_later_run(scratch_settings, real_db, run_dir):
    """Run 1 moves the watermark forward; in run 2 an event 10 minutes behind it is too late, a fresh one is not."""
    publisher = KafkaPublisher(scratch_settings)
    for n in range(31):  # events every 20 s for 10 minutes
        publisher.publish(make_test_event(n, f"BMTC_R9_{n % 10 + 1:02d}", 20 * n))
    publisher.close()
    assert run_job(scratch_settings, run_dir).returncode == 0

    too_late = make_test_event(700, "BMTC_R9_31", 0)  # 10 minutes behind the newest event
    fresh = make_test_event(701, "BMTC_R9_32", 20 * 30 + 60)
    already_seen = make_test_event(5, "BMTC_R9_06", 20 * 5)  # a repeat of an event from run 1
    publisher = KafkaPublisher(scratch_settings)
    for event in (too_late, fresh, already_seen):
        publisher.publish(event)
    publisher.close()
    result = run_job(scratch_settings, run_dir)  # same checkpoint folder: the job resumes
    assert result.returncode == 0, result.stdout[-1500:] + result.stderr[-2500:]

    assert messages_received_by_the_database_step(result) == 1  # run 2: only the fresh event got through Spark
    stored_ids = [row[0] for row in passenger_rows(real_db)]
    assert fresh.event_id in stored_ids
    assert too_late.event_id not in stored_ids
    assert len(stored_ids) == len(set(stored_ids)) == 32  # 31 from run 1 + the fresh one; the repeat added nothing


def test_tc_s06_states_and_predictions_reach_the_database_and_kafka_and_match_an_offline_recomputation(scratch_settings, real_db, run_dir):
    """One bus drives 8 stops of the real route 1097. The job must store 8 occupancy states and 8 predictions, publish
    the same to the two output topics, and produce exactly what the same code gives when run offline."""
    lookup = next_stop_lookup(real_db)
    vehicle, previous, events = "BMTC_R9_41", 0, []
    for i, (boarding, alighting) in enumerate([(4, 0), (3, 1), (5, 2), (2, 1), (6, 3), (1, 0), (4, 2), (3, 1)], start=1):
        events.append(make_stop_event(800 + i, vehicle, i, lookup[("1097", 0, i)], 120 * i, previous, boarding, alighting))
        previous += boarding - alighting

    # What the job will find in the database when it starts, so the offline copy can start from the same memory.
    settings = load_pipeline_config("config/pipeline_config.yaml")
    stored = recent_passenger_visits(real_db, settings.prediction.state_seed_hours)
    leg_lengths = {}
    for route, direction, sequence in lookup:
        leg_lengths[(route, direction)] = max(leg_lengths.get((route, direction), 0), sequence)
    offline = Enricher(FeatureState(leg_lengths), OccupancyModel.load(), lookup, settings.crowding)
    offline.seed(StopVisit.from_mapping(row) for row in stored)
    expected = offline.process([visit_from_event(e) for e in events])

    publisher = KafkaPublisher(scratch_settings)
    for event in events:
        publisher.publish(event)
    publisher.close()
    result = run_job(scratch_settings, run_dir)
    assert result.returncode == 0, result.stdout[-1500:] + result.stderr[-2500:]
    assert "feature memory rebuilt" in result.stderr

    # 1) the database
    with real_db.cursor() as cursor:
        cursor.execute("SELECT stop_sequence, occupancy_pct, crowding_level FROM occupancy_state WHERE vehicle_id = %s ORDER BY 1", (vehicle,))
        states = cursor.fetchall()
        cursor.execute("SELECT current_stop_id, predicted_next_stop_id, predicted_occupancy_pct, model_version FROM predictions "
                       "WHERE vehicle_id = %s ORDER BY prediction_time", (vehicle,))
        predictions = cursor.fetchall()
    assert [s[0] for s in states] == list(range(1, 9)) and len(predictions) == 8
    assert [p[1] for p in predictions] == [lookup[("1097", 0, i + 1)] for i in range(1, 9)]  # the real next stop of each
    assert [p[2] for p in predictions] == pytest.approx([p.predicted_occupancy_pct for p in expected.predictions])
    assert [s[1] for s in states] == pytest.approx([s.occupancy_pct for s in expected.occupancy_states])

    # 2) the Kafka output topics hold the same messages
    prefix = topic_prefix(scratch_settings)
    sent_states = [OccupancyStateEvent.model_validate_json(m.value()) for m in read_topic(scratch_settings.bootstrap_servers, prefix + "occupancy-state", 8)]
    sent_predictions = [PredictionEvent.model_validate_json(m.value()) for m in read_topic(scratch_settings.bootstrap_servers, prefix + "predictions", 8)]
    assert sorted(sent_states, key=lambda s: s.stop_sequence) == expected.occupancy_states
    assert sorted(sent_predictions, key=lambda p: p.prediction_time) == expected.predictions
