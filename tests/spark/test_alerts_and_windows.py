"""TC-S05: overcrowding alerts and 5-minute summaries, with the real Spark job in Docker.

Two tests. The first processes a prepared set of events and checks everything against an offline recomputation.
The second runs the job continuously, like a real deployment, and measures how long an alert takes to appear.
"""

from __future__ import annotations

import time
import uuid
from collections import defaultdict
from datetime import timedelta

import pytest

from db.gtfs_reference import next_stop_lookup
from db.queries import recent_passenger_visits
from ml.features import FeatureState, StopVisit
from ml.model import OccupancyModel
from simulator.kafka_publisher import KafkaPublisher
from simulator.models.pipeline_config import load_pipeline_config
from streaming.enrichment import Enricher, visit_from_event
from streaming.output_models import AlertEvent
from tests.kafka.conftest import read_topic
from tests.spark.conftest import T0, make_stop_event, passenger_rows, run_job, start_job, stop_job, topic_prefix

VEHICLE = "BMTC_R9_51"


def alert_rows(conn, vehicle: str = VEHICLE) -> list[tuple]:
    with conn.cursor() as cursor:
        cursor.execute("SELECT alert_id, created_at, route_id, stop_id, alert_type, occupancy_pct, predicted_occupancy_pct "
                       "FROM alerts WHERE vehicle_id = %s ORDER BY created_at, alert_type", (vehicle,))
        return cursor.fetchall()


def test_tc_s05_alerts_fire_on_crossing_only_and_summaries_match_the_stored_events(scratch_settings, real_db, run_dir):
    lookup = next_stop_lookup(real_db)
    # (boarding, alighting) per stop: 0 -> 20 -> 40 -> 54 (90 %: ALERT at stop 3) -> 56 (still full) -> 46 -> 54 (90 % again: ALERT at stop 6)
    moves = [(20, 0), (20, 0), (14, 0), (2, 0), (0, 10), (8, 0)]
    previous, events = 0, []
    for i, (boarding, alighting) in enumerate(moves, start=1):
        events.append(make_stop_event(1000 + i, VEHICLE, i, lookup[("1097", 0, i)], 120 * i, previous, boarding, alighting))
        previous += boarding - alighting

    settings = load_pipeline_config("config/pipeline_config.yaml")
    stored = recent_passenger_visits(real_db, settings.prediction.state_seed_hours)
    leg_lengths = {}
    for route, direction, sequence in lookup:
        leg_lengths[(route, direction)] = max(leg_lengths.get((route, direction), 0), sequence)
    offline = Enricher(FeatureState(leg_lengths), OccupancyModel.load(), lookup, settings.crowding)
    offline.seed(StopVisit.from_mapping(row) for row in stored)
    expected = offline.process([visit_from_event(e) for e in events]).alerts
    crossings = [a for a in expected if a.alert_type.value == "OVERCROWDING"]
    assert [a.stop_id for a in crossings] == [lookup[("1097", 0, 3)], lookup[("1097", 0, 6)]]  # 40 -> 54 at stop 3, 46 -> 54 at stop 6

    publisher = KafkaPublisher(scratch_settings)
    for event in events:
        publisher.publish(event)
    publisher.close()
    result = run_job(scratch_settings, run_dir)
    assert result.returncode == 0, result.stdout[-1500:] + result.stderr[-2500:]

    # alerts: the two crossings (and any predicted-crowding alerts the model raises), exactly as the offline copy says
    stored_alerts = alert_rows(real_db)
    assert [r[0] for r in stored_alerts] == [a.alert_id for a in sorted(expected, key=lambda a: (a.created_at, a.alert_type.value))]
    assert len([r for r in stored_alerts if r[4] == "OVERCROWDING"]) == 2  # not one per stop while full
    # the same alerts reached the Kafka topic, keyed by route
    sent = [AlertEvent.model_validate_json(m.value()) for m in read_topic(scratch_settings.bootstrap_servers, topic_prefix(scratch_settings) + "alerts", len(expected))]
    assert sorted(sent, key=lambda a: (a.created_at, a.alert_type.value)) == sorted(expected, key=lambda a: (a.created_at, a.alert_type.value))

    # summaries: every stored window equals a fresh grouping of the stored passenger events
    with real_db.cursor() as cursor:
        cursor.execute("SELECT event_timestamp, route_id, boarding_count, alighting_count, current_occupancy, total_capacity "
                       "FROM passenger_flow WHERE event_timestamp >= %s AND event_timestamp < %s", (T0, T0 + timedelta(hours=1)))
        groups = defaultdict(list)
        for stamp, route, board, alight, current, capacity in cursor.fetchall():
            groups[(route, stamp.replace(minute=stamp.minute // 5 * 5, second=0, microsecond=0))].append((board, alight, 100.0 * current / capacity))
        cursor.execute("SELECT route_id, window_start, window_end, avg_occupancy_pct, total_boardings, total_alightings FROM window_aggregate "
                       "WHERE window_start >= %s AND window_start < %s", (T0, T0 + timedelta(hours=1)))
        windows = {(route, start): (end, avg, boarded, alighted) for route, start, end, avg, boarded, alighted in cursor.fetchall()}
    assert windows and set(windows) == set(groups)
    for key, items in groups.items():
        end, avg, boarded, alighted = windows[key]
        assert end == key[1] + timedelta(minutes=5)
        assert (boarded, alighted) == (sum(i[0] for i in items), sum(i[1] for i in items))
        assert avg == pytest.approx(sum(i[2] for i in items) / len(items))


def test_tc_s05_an_alert_reaches_the_database_and_kafka_within_one_micro_batch(scratch_settings, real_db, run_dir):
    """The job runs continuously. After it has proved it is working, one bus crosses 85 %: the alert must be
    stored within 5 seconds of the event being published, and be on the alerts topic."""
    lookup = next_stop_lookup(real_db)
    warm_up = make_stop_event(1100, VEHICLE, 1, lookup[("1097", 0, 1)], 0, previous=10, boarding=2, alighting=0)
    crowded = make_stop_event(1101, VEHICLE, 2, lookup[("1097", 0, 2)], 120, previous=48, boarding=6, alighting=0)  # 80 % -> 90 %

    publisher = KafkaPublisher(scratch_settings)
    publisher.publish(warm_up)
    publisher.close()
    name = f"bmtc-spark-test-{uuid.uuid4().hex[:8]}"
    process = start_job(scratch_settings, run_dir, name)
    try:
        deadline = time.monotonic() + 420  # JVM start, connector from cache, first batch
        while not any(r[0] == warm_up.event_id for r in passenger_rows(real_db)):
            real_db.rollback()  # see rows committed by the other process
            assert time.monotonic() < deadline and process.poll() is None, (run_dir / "job.log").read_text(encoding="utf-8")[-3000:]
            time.sleep(1)

        publisher = KafkaPublisher(scratch_settings)
        publisher.publish(crowded)
        publisher.close()
        started = time.monotonic()
        while not alert_rows(real_db):
            real_db.rollback()
            assert time.monotonic() - started < 30, "no alert after 30 seconds\n" + (run_dir / "job.log").read_text(encoding="utf-8")[-3000:]
            time.sleep(0.1)
        latency = time.monotonic() - started
        print(f"\n[TC-S05] crowded event published -> alert stored in the database after {latency:.2f} s")

        [stored] = alert_rows(real_db)
        sent = read_topic(scratch_settings.bootstrap_servers, topic_prefix(scratch_settings) + "alerts", 1, timeout_sec=15)
        assert len(sent) == 1 and sent[0].key().decode() == "1097"  # keyed by route
        assert AlertEvent.model_validate_json(sent[0].value()).alert_id == stored[0]
    finally:
        stop_job(name, process)

    assert latency <= 5.0, f"the alert took {latency:.2f} s (limit 5 s)"
