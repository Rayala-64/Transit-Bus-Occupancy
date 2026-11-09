"""TC-K04: Kafka keeps messages while a consumer is away; the consumer then catches up with nothing lost."""

from __future__ import annotations

import json
import time
import uuid
from datetime import UTC, datetime, timedelta

from confluent_kafka import Consumer, TopicPartition

from simulator.event_generator import make_event_id, telemetry_event
from simulator.kafka_publisher import KafkaPublisher
from simulator.models.events import VehicleStatus
from simulator.vehicle_sim import BusSnapshot

START = datetime(2026, 11, 9, 8, 0, tzinfo=UTC)
WALL = datetime(2026, 11, 9, 14, 0, tzinfo=UTC)
BUSES = [f"BMTC_R{r}_{b:02d}" for r in (1, 2, 3) for b in range(1, 11)]
MISSED = 150  # PRD: "150 new simulator events buffered in Kafka"


def make_event(number: int):
    snap = BusSnapshot(
        timestamp=START + timedelta(seconds=5 * number), vehicle_id=BUSES[number % 30], vehicle_name="KA-01-F-4500",
        route_id="1097", trip_id="4759", direction_id=0, stop_sequence=3, current_stop_id="S3", next_stop_id="S4",
        latitude=12.97, longitude=77.64, distance_m=100.0, speed_kmph=20.0, delay_sec=0, occupancy=10,
        status=VehicleStatus.IN_TRANSIT,
    )
    return telemetry_event(snap, make_event_id(42, "VEHICLE_TELEMETRY", number), WALL)


def publish(settings, numbers) -> None:
    publisher = KafkaPublisher(settings)
    for number in numbers:
        publisher.publish(make_event(number))
    assert publisher.close().delivered == len(list(numbers))


def lag(bootstrap: str, group: str, topic: str, partitions: int = 3) -> int:
    """Messages in the topic that this group has not yet committed past (what kafka-consumer-groups shows as LAG)."""
    consumer = Consumer({"bootstrap.servers": bootstrap, "group.id": group, "enable.auto.commit": False})
    try:
        total = 0
        for tp in consumer.committed([TopicPartition(topic, p) for p in range(partitions)], timeout=10):
            low, high = consumer.get_watermark_offsets(tp, timeout=10)
            position = tp.offset if tp.offset >= 0 else low  # nothing committed yet: the whole log is lag
            total += high - position
        return total
    finally:
        consumer.close()


def consume_and_commit(bootstrap: str, group: str, topic: str, expected: int, quiet_sec: float = 2.0) -> list[str]:
    """Join the group, read until `expected` messages arrive (then wait to see no extras), commit, leave."""
    consumer = Consumer(
        {"bootstrap.servers": bootstrap, "group.id": group, "auto.offset.reset": "earliest", "enable.auto.commit": False}
    )
    event_ids: list[str] = []
    try:
        consumer.subscribe([topic])
        deadline = time.monotonic() + 30
        while len(event_ids) < expected and time.monotonic() < deadline:
            message = consumer.poll(0.5)
            if message is not None and message.error() is None:
                event_ids.append(json.loads(message.value())["event_id"])
        extra_until = time.monotonic() + quiet_sec  # anything beyond `expected` would be a duplicate
        while time.monotonic() < extra_until:
            message = consumer.poll(0.3)
            if message is not None and message.error() is None:
                event_ids.append(json.loads(message.value())["event_id"])
        consumer.commit(asynchronous=False)
    finally:
        consumer.close()
    return event_ids


def test_tc_k04_lag_builds_while_the_consumer_is_away_then_drains_to_zero(scratch_settings, capsys):
    bootstrap = scratch_settings.bootstrap_servers
    topic = scratch_settings.topic_for_event("VEHICLE_TELEMETRY").name
    group = f"test-replay-{uuid.uuid4().hex[:8]}"

    # 1. A consumer reads the first 20 events and commits, so it is fully caught up.
    publish(scratch_settings, range(0, 20))
    first = consume_and_commit(bootstrap, group, topic, expected=20)
    assert len(first) == 20
    assert lag(bootstrap, group, topic) == 0

    # 2. The consumer stops ("crashes") while the simulator keeps sending.
    publish(scratch_settings, range(20, 20 + MISSED))
    lag_while_away = lag(bootstrap, group, topic)
    assert lag_while_away == MISSED

    # 3. It restarts in the same group and resumes from its committed position.
    second = consume_and_commit(bootstrap, group, topic, expected=MISSED)
    missed_ids = [make_event_id(42, "VEHICLE_TELEMETRY", n) for n in range(20, 20 + MISSED)]
    assert sorted(second) == sorted(missed_ids), "every missed event arrives once; none lost, none repeated, none re-read"
    assert lag(bootstrap, group, topic) == 0

    with capsys.disabled():
        print(f"\n[TC-K04] lag before outage 0 -> while away {lag_while_away} -> after restart 0; "
              f"{len(second)} events replayed, none lost")


def test_tc_k04_a_new_group_can_replay_the_whole_log(scratch_settings):
    """A different group has its own position, so it can read everything again (the replay property)."""
    bootstrap = scratch_settings.bootstrap_servers
    topic = scratch_settings.topic_for_event("VEHICLE_TELEMETRY").name
    publish(scratch_settings, range(0, 40))
    reader_one = consume_and_commit(bootstrap, f"test-a-{uuid.uuid4().hex[:6]}", topic, expected=40)
    reader_two = consume_and_commit(bootstrap, f"test-b-{uuid.uuid4().hex[:6]}", topic, expected=40)
    assert sorted(reader_one) == sorted(reader_two) and len(reader_one) == 40
