"""TC-K02: events with the same key always land on the same partition, in order."""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime, timedelta

from simulator.event_generator import make_event_id, telemetry_event
from simulator.kafka_publisher import KafkaPublisher, partition_for_key
from simulator.models.events import VehicleStatus
from simulator.vehicle_sim import BusSnapshot
from tests.kafka.conftest import read_topic

START = datetime(2026, 11, 9, 8, 0, tzinfo=UTC)
WALL = datetime(2026, 11, 9, 14, 0, tzinfo=UTC)


def event(vehicle: str, number: int):
    snap = BusSnapshot(
        timestamp=START + timedelta(seconds=5 * number), vehicle_id=vehicle, vehicle_name="KA-01-F-4500",
        route_id="1097", trip_id="4759", direction_id=0, stop_sequence=3, current_stop_id="S3", next_stop_id="S4",
        latitude=12.97, longitude=77.64, distance_m=100.0, speed_kmph=20.0, delay_sec=0, occupancy=10,
        status=VehicleStatus.IN_TRANSIT,
    )
    return telemetry_event(snap, make_event_id(42, "VEHICLE_TELEMETRY", number), WALL)


def test_tc_k02_fifty_events_for_one_bus_share_a_partition_with_rising_offsets(scratch_settings):
    deliveries = []
    publisher = KafkaPublisher(scratch_settings, on_delivery=deliveries.append)
    for i in range(50):
        publisher.publish(event("BMTC_R1_01", i))
    summary = publisher.close()

    assert summary.delivered == 50 and summary.failed == 0
    assert len({d.partition for d in deliveries}) == 1
    offsets = [d.offset for d in deliveries]
    assert offsets == list(range(offsets[0], offsets[0] + 50)), "offsets must rise by exactly one"


def test_tc_k02_broker_agrees_with_the_python_murmur2_calculation(scratch_settings):
    """Proves partitioner=murmur2_random is really in use (librdkafka's own default is CRC32)."""
    deliveries = []
    publisher = KafkaPublisher(scratch_settings, on_delivery=deliveries.append)
    buses = [f"BMTC_R{r}_{b:02d}" for r in (1, 2, 3) for b in range(1, 11)]
    for i, bus in enumerate(buses):
        publisher.publish(event(bus, i))
    publisher.close()

    assert len(deliveries) == 30
    for delivery in deliveries:
        assert delivery.partition == partition_for_key(delivery.key, 3), delivery.key


def test_tc_k02_events_come_back_in_the_order_they_were_sent(scratch_settings):
    publisher = KafkaPublisher(scratch_settings)
    for i in range(50):
        publisher.publish(event("BMTC_R2_04", i))
    publisher.close()

    topic = scratch_settings.topic_for_event("VEHICLE_TELEMETRY").name
    messages = read_topic(scratch_settings.bootstrap_servers, topic, expected=50)
    assert len(messages) == 50
    assert len({m.partition() for m in messages}) == 1
    ordered = sorted(messages, key=lambda m: m.offset())
    sent_order = [make_event_id(42, "VEHICLE_TELEMETRY", i) for i in range(50)]
    assert [json.loads(m.value())["event_id"] for m in ordered] == sent_order


def test_tc_k02_the_key_is_the_vehicle_and_event_time_stays_in_the_payload(scratch_settings):
    before = int(time.time() * 1000)
    publisher = KafkaPublisher(scratch_settings)
    publisher.publish(event("BMTC_R3_09", 7))
    publisher.close()
    topic = scratch_settings.topic_for_event("VEHICLE_TELEMETRY").name
    (message,) = read_topic(scratch_settings.bootstrap_servers, topic, expected=1)
    assert message.key() == b"BMTC_R3_09"
    # Kafka's own timestamp is the real send time (B12) ...
    assert before - 1000 <= message.timestamp()[1] <= int(time.time() * 1000) + 1000
    # ... while the simulated event time travels inside the JSON.
    assert json.loads(message.value())["event_timestamp"] == "2026-11-09T08:00:35Z"


def test_tc_k02_a_simulated_time_far_ahead_of_the_clock_is_accepted(scratch_settings):
    """The bug this guards against: Kafka 4.x rejected messages dated over 1 hour in the future."""
    deliveries = []
    publisher = KafkaPublisher(scratch_settings, on_delivery=deliveries.append)
    late_evening = event("BMTC_R1_01", 0).model_copy(update={"event_timestamp": START + timedelta(hours=14)})
    publisher.publish(late_evening)
    assert publisher.close().delivered == 1 and len(deliveries) == 1


def test_tc_k02_the_thirty_buses_spread_is_reported(scratch_settings, capsys):
    publisher = KafkaPublisher(scratch_settings)
    buses = [f"BMTC_R{r}_{b:02d}" for r in (1, 2, 3) for b in range(1, 11)]
    for i, bus in enumerate(buses):
        publisher.publish(event(bus, i))
    summary = publisher.close()
    topic = scratch_settings.topic_for_event("VEHICLE_TELEMETRY").name
    spread = {p: n for (t, p), n in sorted(summary.keys_per_partition.items()) if t == topic}
    with capsys.disabled():
        print(f"\n[TC-K02] 30 buses over 3 partitions (buses per partition): {spread}")
    assert sum(spread.values()) == 30
