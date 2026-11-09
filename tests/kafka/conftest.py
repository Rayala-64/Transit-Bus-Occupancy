"""Shared set-up for the tests that need the real local Kafka broker.

If the broker is not running these tests are SKIPPED, not passed. Start it with:
    docker compose up -d
    python -m infra.kafka.create_topics

Tests that publish use throw-away topics (test-<id>-...), so they never touch the real ones.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from confluent_kafka import Consumer, KafkaException
from confluent_kafka.admin import AdminClient, NewTopic

from simulator.event_generator import make_event_id, telemetry_event
from simulator.models.events import VehicleStatus
from simulator.models.kafka_config import KafkaSettings, load_kafka_config
from simulator.vehicle_sim import BusSnapshot

SIM_START = datetime(2026, 11, 9, 8, 0, tzinfo=UTC)
WALL_CLOCK = datetime(2026, 11, 9, 14, 0, tzinfo=UTC)


def make_event(vehicle: str, number: int):
    """A valid telemetry event for tests: event `number` of a bus, 5 simulated seconds apart."""
    snap = BusSnapshot(
        timestamp=SIM_START + timedelta(seconds=5 * number), vehicle_id=vehicle, vehicle_name="KA-01-F-4500",
        route_id="1097", trip_id="4759", direction_id=0, stop_sequence=3, current_stop_id="S3", next_stop_id="S4",
        latitude=12.97, longitude=77.64, distance_m=100.0, speed_kmph=20.0, delay_sec=0, occupancy=10,
        status=VehicleStatus.IN_TRANSIT,
    )
    return telemetry_event(snap, make_event_id(42, "VEHICLE_TELEMETRY", number), WALL_CLOCK)


def pytest_collection_modifyitems(items):
    for item in items:
        if "tests/kafka/" in item.nodeid.replace("\\", "/"):
            item.add_marker(pytest.mark.kafka)


@pytest.fixture(scope="session")
def kafka_settings() -> KafkaSettings:
    return load_kafka_config("config/kafka_config.yaml")


@pytest.fixture(scope="session")
def admin(kafka_settings) -> AdminClient:
    client = AdminClient({"bootstrap.servers": kafka_settings.bootstrap_servers})
    try:
        client.list_topics(timeout=5)
    except KafkaException:
        pytest.skip(f"no Kafka broker at {kafka_settings.bootstrap_servers} (docker compose up -d)")
    return client


@pytest.fixture
def scratch_settings(kafka_settings, admin) -> Iterator[KafkaSettings]:
    """The real config with every topic renamed test-<id>-<name>, created now and deleted afterwards."""
    prefix = f"test-{uuid.uuid4().hex[:8]}-"
    renamed = [t.model_copy(update={"name": prefix + t.name}) for t in kafka_settings.topics]
    for future in admin.create_topics(
        [NewTopic(t.name, t.partitions, t.replication_factor, config=t.to_topic_config()) for t in renamed]
    ).values():
        future.result()
    yield kafka_settings.model_copy(update={"topics": renamed})
    for future in admin.delete_topics([t.name for t in renamed]).values():
        try:
            future.result()
        except KafkaException:
            pass  # cleanup must never hide the real test result


def read_topic(bootstrap: str, topic: str, expected: int, timeout_sec: float = 20) -> list:
    """Read messages from the start of a topic until `expected` arrive or time runs out."""
    consumer = Consumer(
        {
            "bootstrap.servers": bootstrap,
            "group.id": f"test-reader-{uuid.uuid4().hex[:8]}",
            "auto.offset.reset": "earliest",
            "enable.auto.commit": False,
        }
    )
    messages = []
    try:
        consumer.subscribe([topic])
        deadline = time.monotonic() + timeout_sec
        while len(messages) < expected and time.monotonic() < deadline:
            message = consumer.poll(0.5)
            if message is not None and message.error() is None:
                messages.append(message)
    finally:
        consumer.close()
    return messages
