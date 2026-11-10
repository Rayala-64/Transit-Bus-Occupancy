"""TC-S04: kill the streaming job in the middle of its work, wait, restart it from its checkpoint.

The job is stopped with SIGKILL (a crash, not a polite shutdown). Afterwards nothing may be lost, nothing may be stored
twice, and the results must be exactly those of a run that never crashed.

Three buses drive three DIFFERENT routes and use made-up stop ids, so each bus's features depend only on its own events.
That makes the comparison with an offline run exact, whatever the order Spark happened to read the buses in.
"""

from __future__ import annotations

import re
import time
import uuid
from collections import Counter

import pytest

from db.gtfs_reference import next_stop_lookup
from ml.features import FeatureState
from ml.model import OccupancyModel
from simulator.kafka_publisher import KafkaPublisher
from simulator.models.pipeline_config import load_pipeline_config
from streaming.enrichment import Enricher, visit_from_event
from streaming.output_models import AlertEvent, OccupancyStateEvent, PredictionEvent
from tests.kafka.conftest import read_topic
from tests.spark.conftest import TEST_VEHICLES, kill_job, make_stop_event, start_job, stop_job, topic_prefix

BUSES = [("BMTC_R9_61", "1097"), ("BMTC_R9_62", "1066"), ("BMTC_R9_63", "1695")]
STOPS = 30
WAIT_AFTER_KILL_SEC = 20  # the pause in the PRD's test case


def bus_events(first_stop: int, last_stop: int) -> list:
    """Events for stops first_stop..last_stop of every bus: +3 passengers a stop until stop 17 (52 = 87 %: an alert), then -6."""
    events = []
    for number, (vehicle, route) in enumerate(BUSES):
        occupancy = 0
        for stop in range(1, last_stop + 1):
            boarding, alighting = (4, min(1, occupancy)) if stop <= 17 else (0, min(6, occupancy))
            previous, occupancy = occupancy, occupancy + boarding - alighting
            if stop >= first_stop:
                events.append(make_stop_event(
                    2000 + 100 * number + stop, vehicle, stop, f"{vehicle}-STOP{stop}", 120 * stop + 7 * number,
                    previous, boarding, alighting, route_id=route))
    return events


def stored_ids(conn, table: str, column: str = "event_id") -> list[str]:
    conn.rollback()
    with conn.cursor() as cursor:
        cursor.execute(f"SELECT {column} FROM {table} WHERE vehicle_id LIKE %s", (TEST_VEHICLES,))
        return [row[0] for row in cursor.fetchall()]


def count(conn, table: str) -> int:
    conn.rollback()
    with conn.cursor() as cursor:
        cursor.execute(f"SELECT COUNT(*) FROM {table} WHERE vehicle_id LIKE %s", (TEST_VEHICLES,))
        return cursor.fetchone()[0]


def wait_until(condition, seconds: float, what: str, log=None) -> None:
    deadline = time.monotonic() + seconds
    while not condition():
        detail = log.read_text(encoding="utf-8")[-2500:] if log is not None and log.exists() else ""
        assert time.monotonic() < deadline, f"timed out waiting for {what}\n{detail}"
        time.sleep(1)


def received(log_text: str) -> int:
    return sum(int(n) for n in re.findall(r"received (\d+) messages", log_text))


def publish(settings, events) -> None:
    publisher = KafkaPublisher(settings)
    for event in events:
        publisher.publish(event)
    publisher.close()


@pytest.mark.parametrize("crash_point", ["events_waiting", "just_after_a_commit"])
def test_tc_s04_a_killed_job_resumes_from_its_checkpoint_with_nothing_lost_or_duplicated(crash_point, scratch_settings, real_db, run_dir):
    """crash_point 'events_waiting': the job dies about a second after new events were published (usually before it
    has started on them). 'just_after_a_commit': it dies the instant the first row of the new batch is in the database,
    which is the dangerous moment: stored, but Spark may not yet have recorded that the batch is finished."""
    first, second, third = bus_events(1, 10), bus_events(11, 20), bus_events(21, STOPS)
    everything = first + second + third  # 90 events
    lookup = next_stop_lookup(real_db)
    leg_lengths = {}
    for route, direction, sequence in lookup:
        leg_lengths[(route, direction)] = max(leg_lengths.get((route, direction), 0), sequence)
    settings = load_pipeline_config("config/pipeline_config.yaml")
    expected = Enricher(FeatureState(leg_lengths), OccupancyModel.load(), lookup, settings.crowding).process(
        [visit_from_event(e) for e in everything])  # what a run that never crashed would produce
    assert sum(1 for a in expected.alerts if a.alert_type.value == "OVERCROWDING") == 3  # one crossing per bus, at stop 17

    # --- run 1: process the first events, then publish more and kill the job while it is working ---
    publish(scratch_settings, first)
    name1, name2 = (f"bmtc-spark-test-{uuid.uuid4().hex[:8]}" for _ in range(2))
    job = start_job(scratch_settings, run_dir, name1, "run1.log")
    try:
        wait_until(lambda: count(real_db, "passenger_flow") == len(first), 420, "the first events", run_dir / "run1.log")
        # Wait until Spark has recorded batch 0 as finished (its commit file exists). Storing in the database comes
        # earlier than the commit, and the Kafka publish sits in between, so without this batch 0 may be replayed.
        commits = run_dir / "checkpoints" / "events" / "commits"
        wait_until(lambda: commits.exists() and any(not f.name.startswith(".") and not f.name.endswith(".crc") for f in commits.iterdir()),
                   120, "Spark to commit the first batch", run_dir / "run1.log")
        publish(scratch_settings, second)
        if crash_point == "events_waiting":
            time.sleep(1.0)
        else:  # watch the database and pull the plug the moment the next batch lands
            deadline = time.monotonic() + 120
            while count(real_db, "passenger_flow") <= len(first):
                assert time.monotonic() < deadline, "the second batch never arrived"
                time.sleep(0.02)
    finally:
        kill_job(name1, job)

    # The batch in flight when the job died was stored completely or not at all (one transaction).
    stored_when_killed = count(real_db, "passenger_flow")
    assert len(first) <= stored_when_killed <= len(first) + len(second)
    assert count(real_db, "occupancy_state") == stored_when_killed
    print(f"\n[TC-S04/{crash_point}] job killed with {stored_when_killed} of {len(first) + len(second)} events stored; waiting {WAIT_AFTER_KILL_SEC} s")

    # --- while the job is down, more events arrive ---
    time.sleep(WAIT_AFTER_KILL_SEC)
    publish(scratch_settings, third)

    # --- run 2: restart on the SAME checkpoint folder ---
    job = start_job(scratch_settings, run_dir, name2, "run2.log")
    try:
        wait_until(lambda: count(real_db, "passenger_flow") == len(everything), 420, "all events after the restart", run_dir / "run2.log")
        time.sleep(6)  # a few more batches: if anything were going to be stored twice, it would show now
    finally:
        stop_job(name2, job)

    # 1) nothing lost, nothing extra
    ids = stored_ids(real_db, "passenger_flow")
    assert sorted(ids) == sorted(e.event_id for e in everything)
    # 2) no duplicate rows anywhere
    assert count(real_db, "occupancy_state") == len(everything) and count(real_db, "predictions") == len(expected.predictions)
    real_db.rollback()
    with real_db.cursor() as cursor:
        for table, time_column in (("passenger_flow", "event_timestamp"), ("occupancy_state", "event_timestamp"), ("predictions", "prediction_time")):
            cursor.execute(f"SELECT COUNT(*) FROM (SELECT 1 FROM {table} WHERE vehicle_id LIKE %s GROUP BY vehicle_id, {time_column} HAVING COUNT(*) > 1) d", (TEST_VEHICLES,))
            assert cursor.fetchone()[0] == 0, f"duplicate rows in {table}"
        cursor.execute("SELECT COUNT(*), COUNT(DISTINCT alert_id) FROM alerts WHERE vehicle_id LIKE %s", (TEST_VEHICLES,))
        assert cursor.fetchone() == (len(expected.alerts), len(expected.alerts))
    # 3) it resumed: the second run did not read everything again
    run1, run2 = received((run_dir / "run1.log").read_text(encoding="utf-8")), received((run_dir / "run2.log").read_text(encoding="utf-8"))
    print(f"[TC-S04/{crash_point}] messages handled: run 1 = {run1}, run 2 = {run2}, distinct events = {len(everything)}")
    assert len(third) <= run2 <= len(second) + len(third) and run1 + run2 >= len(everything)
    # 4) the results are exactly those of a run that never crashed
    real_db.rollback()
    with real_db.cursor() as cursor:
        cursor.execute("SELECT vehicle_id, event_timestamp, occupancy_pct, crowding_level, headway_sec FROM occupancy_state "
                       "WHERE vehicle_id LIKE %s ORDER BY event_timestamp, vehicle_id", (TEST_VEHICLES,))
        states = cursor.fetchall()
        cursor.execute("SELECT vehicle_id, prediction_time, predicted_next_stop_id, predicted_occupancy_pct FROM predictions "
                       "WHERE vehicle_id LIKE %s ORDER BY prediction_time, vehicle_id", (TEST_VEHICLES,))
        predictions = cursor.fetchall()
        cursor.execute("SELECT alert_id FROM alerts WHERE vehicle_id LIKE %s", (TEST_VEHICLES,))
        alert_ids = sorted(row[0] for row in cursor.fetchall())
    by_time = lambda items, key: sorted(items, key=key)  # noqa: E731
    want_states = by_time(expected.occupancy_states, lambda s: (s.event_timestamp, s.vehicle_id))
    assert [(s[0], s[1], s[3]) for s in states] == [(s.vehicle_id, s.event_timestamp, s.crowding_level.value) for s in want_states]
    assert [s[2] for s in states] == pytest.approx([s.occupancy_pct for s in want_states])
    assert all(s[4] is None for s in states)  # each bus is alone at its stops
    want_predictions = by_time(expected.predictions, lambda p: (p.prediction_time, p.vehicle_id))
    assert [(p[0], p[1], p[2]) for p in predictions] == [(p.vehicle_id, p.prediction_time, p.predicted_next_stop_id) for p in want_predictions]
    assert [p[3] for p in predictions] == pytest.approx([p.predicted_occupancy_pct for p in want_predictions])
    assert alert_ids == sorted(a.alert_id for a in expected.alerts)

    # 5) Kafka: at-least-once, never fewer; any repeat is an identical copy (a replayed batch), and nothing is missing
    prefix, bootstrap = topic_prefix(scratch_settings), scratch_settings.bootstrap_servers
    for topic, model, key, wanted in (
        ("occupancy-state", OccupancyStateEvent, lambda m: m.source_event_id, len(expected.occupancy_states)),
        ("predictions", PredictionEvent, lambda m: m.source_event_id, len(expected.predictions)),
        ("alerts", AlertEvent, lambda m: m.alert_id, len(expected.alerts)),
    ):
        messages = read_topic(bootstrap, prefix + topic, 10_000, timeout_sec=12)
        bodies = Counter(m.value() for m in messages)
        parsed = {key(model.model_validate_json(body)) for body in bodies}
        assert len(parsed) == wanted, f"{topic}: {len(parsed)} distinct messages, expected {wanted}"
        print(f"[TC-S04/{crash_point}] topic {topic}: {len(messages)} messages for {wanted} distinct (repeats from the replay: {len(messages) - wanted})")
        assert len(bodies) == wanted  # every repeat is byte-for-byte identical to its first copy
