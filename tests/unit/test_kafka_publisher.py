from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from simulator.event_generator import make_event_id, passenger_event, telemetry_event
from confluent_kafka import KafkaException

from simulator.kafka_publisher import KafkaPublisher, PublishError, murmur2, partition_for_key
from simulator.models.events import VehicleStatus
from simulator.models.kafka_config import load_kafka_config
from simulator.passenger_sim import StopResult
from simulator.vehicle_sim import BusSnapshot, StopVisit

NOW = datetime(2026, 11, 9, 8, 30, 10, tzinfo=UTC)
WALL = datetime(2026, 11, 9, 14, 0, 0, tzinfo=UTC)


class FakeMessage:
    def __init__(self, topic, key, partition, offset):
        self._topic, self._key, self._partition, self._offset = topic, key, partition, offset

    def topic(self): return self._topic
    def key(self): return self._key
    def partition(self): return self._partition
    def offset(self): return self._offset


class FakeProducer:
    """Stands in for confluent_kafka.Producer. Delivers on poll() like the real one."""

    def __init__(self, config, partitions=3, buffer_limit=None, fail_delivery=False, unflushable=0, broker_down=False):
        self.config = config
        self.broker_down = broker_down
        self.partitions = partitions
        self.buffer_limit = buffer_limit
        self.fail_delivery = fail_delivery
        self.unflushable = unflushable
        self.produced = []  # every produce() call
        self.pending = []
        self.offsets = {}
        self.polls = []
        self.flushes = []

    def produce(self, topic, value=None, key=None, on_delivery=None, **unexpected):
        if self.buffer_limit is not None and len(self.pending) >= self.buffer_limit:
            raise BufferError("queue full")
        record = {"topic": topic, "value": value, "key": key, "extra": unexpected}
        self.produced.append(record)
        self.pending.append((record, on_delivery))

    def list_topics(self, timeout=None):
        if self.broker_down:
            raise KafkaException("Failed to get metadata: Local: Broker transport failure")
        return object()

    def poll(self, timeout=0):
        self.polls.append(timeout)
        self._deliver()
        return 0

    def flush(self, timeout=None):
        self.flushes.append(timeout)
        self._deliver()
        return self.unflushable

    def _deliver(self):
        pending, self.pending = self.pending, []
        for record, callback in pending:
            if self.fail_delivery:
                callback("broker said no", FakeMessage(record["topic"], record["key"], -1, -1))
                continue
            partition = partition_for_key(record["key"], self.partitions)
            offset = self.offsets.get((record["topic"], partition), 0)
            self.offsets[(record["topic"], partition)] = offset + 1
            callback(None, FakeMessage(record["topic"], record["key"], partition, offset))


@pytest.fixture(scope="module")
def settings():
    return load_kafka_config("config/kafka_config.yaml", environ={})


def make_publisher(settings, on_delivery=None, **fake_options):
    holder = {}

    def factory(config):
        holder["producer"] = FakeProducer(config, **fake_options)
        return holder["producer"]

    publisher = KafkaPublisher(settings, producer_factory=factory, on_delivery=on_delivery)
    return publisher, holder["producer"]


def snapshot(vehicle="BMTC_R1_01"):
    return BusSnapshot(
        timestamp=NOW, vehicle_id=vehicle, vehicle_name="KA-01-F-4500", route_id="1097", trip_id="4759",
        direction_id=0, stop_sequence=3, current_stop_id="S3", next_stop_id="S4", latitude=12.97, longitude=77.64,
        distance_m=100.0, speed_kmph=20.0, delay_sec=5, occupancy=10, status=VehicleStatus.IN_TRANSIT,
    )


def telemetry(vehicle="BMTC_R1_01", counter=0):
    return telemetry_event(snapshot(vehicle), make_event_id(42, "VEHICLE_TELEMETRY", counter), WALL)


def passenger(vehicle="BMTC_R1_01", counter=0):
    visit = StopVisit(
        timestamp=NOW, vehicle_id=vehicle, route_id="1097", trip_id="4759", direction_id=0, stop_sequence=3,
        stop_id="S3", previous_occupancy=10,
        passengers=StopResult(boarding=2, alighting=1, occupancy=11, seated=11, standing=0, available=49), dwell_sec=20,
    )
    return passenger_event(visit, 60, make_event_id(42, "PASSENGER_FLOW", counter), WALL)


# --- Hashing ---


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (b"21", -973932308),
        (b"foobar", -790332482),
        (b"a-little-bit-long-string", -985981536),
        (b"a-little-bit-longer-string", -1486304829),
        (b"lkjh234lh9fiuh90y23oiuhsafujhadof229phr9h19h89h8", -58897971),
        (b"abc", 479470107),
        (b"", 275646681),
    ],
)
def test_murmur2_matches_kafkas_published_test_values(text, expected):
    assert murmur2(text) == expected


def test_partition_is_stable_and_in_range():
    keys = [f"BMTC_R{r}_{b:02d}" for r in (1, 2, 3) for b in range(1, 11)]
    first = [partition_for_key(k, 3) for k in keys]
    assert first == [partition_for_key(k, 3) for k in keys]
    assert set(first) <= {0, 1, 2}


def test_partition_ignores_the_sign_bit_instead_of_using_abs():
    # murmur2(b"21") is negative; masking the sign bit keeps it in 0..n-1.
    assert partition_for_key(b"21", 3) == (-973932308 & 0x7FFFFFFF) % 3


def test_string_and_bytes_keys_agree():
    assert partition_for_key("BMTC_R1_01", 3) == partition_for_key(b"BMTC_R1_01", 3)


def test_the_thirty_buses_use_more_than_one_partition():
    keys = [f"BMTC_R{r}_{b:02d}" for r in (1, 2, 3) for b in range(1, 11)]
    assert len({partition_for_key(k, 3) for k in keys}) > 1


# --- Producer set-up ---


def test_producer_is_built_with_the_idempotent_settings(settings):
    _, producer = make_publisher(settings)
    assert producer.config["acks"] == "all" and producer.config["enable.idempotence"] is True
    assert producer.config["partitioner"] == "murmur2_random"
    assert producer.config["bootstrap.servers"] == "localhost:9092"
    assert callable(producer.config["error_cb"])


# --- Routing ---


def test_telemetry_goes_to_its_topic_keyed_by_vehicle(settings):
    publisher, producer = make_publisher(settings)
    publisher.publish(telemetry("BMTC_R2_07"))
    record = producer.produced[0]
    assert record["topic"] == "vehicle-telemetry" and record["key"] == b"BMTC_R2_07"


def test_passenger_flow_goes_to_its_topic(settings):
    publisher, producer = make_publisher(settings)
    publisher.publish(passenger())
    assert producer.produced[0]["topic"] == "passenger-flow"


def test_value_is_the_events_json(settings):
    publisher, producer = make_publisher(settings)
    event = telemetry()
    publisher.publish(event)
    assert json.loads(producer.produced[0]["value"]) == json.loads(event.model_dump_json())


def test_no_custom_kafka_timestamp_is_sent(settings):
    """Kafka 4.x rejects a message dated over 1 hour ahead of its clock; the simulated clock is not real UTC."""
    publisher, producer = make_publisher(settings)
    publisher.publish(telemetry())
    assert producer.produced[0]["extra"] == {}  # nothing but topic, key, value and the callback
    assert json.loads(producer.produced[0]["value"])["event_timestamp"] == "2026-11-09T08:30:10Z"


def test_all_events_of_one_bus_use_the_same_partition_with_rising_offsets(settings):
    records = []
    publisher, _ = make_publisher(settings, on_delivery=records.append)
    for i in range(50):
        publisher.publish(telemetry("BMTC_R1_01", i))
    publisher.close()
    assert len(records) == 50
    assert {r.partition for r in records} == {partition_for_key("BMTC_R1_01", 3)}
    offsets = [r.offset for r in records]
    assert offsets == sorted(offsets) and len(set(offsets)) == 50


# --- Back-pressure and failures ---


def test_check_connection_passes_when_a_broker_answers(settings):
    publisher, _ = make_publisher(settings)
    publisher.check_connection()


def test_check_connection_fails_fast_with_a_helpful_message(settings):
    publisher, _ = make_publisher(settings, broker_down=True)
    with pytest.raises(PublishError, match="docker compose up -d"):
        publisher.check_connection()


def test_publish_polls_so_delivery_callbacks_run(settings):
    publisher, producer = make_publisher(settings)
    publisher.publish(telemetry())
    assert producer.polls == [0]
    assert publisher.summary().delivered == 1


def test_a_full_queue_waits_for_room_instead_of_losing_the_event(settings):
    publisher, producer = make_publisher(settings, buffer_limit=1)
    producer.pending.append(({"topic": "t", "key": b"x", "value": b"", "timestamp": 0}, lambda *_: None))
    publisher.publish(telemetry())  # the first produce() raises BufferError, a poll frees room, the retry works
    assert len(producer.produced) == 1
    assert 0.1 in producer.polls


def test_a_queue_that_never_empties_ends_in_an_error(settings):
    fast = settings.model_copy(update={"producer": settings.producer.model_copy(update={"delivery_timeout_ms": 50})})
    publisher, _ = make_publisher(fast, buffer_limit=0)
    with pytest.raises(PublishError, match="queue stayed full"):
        publisher.publish(telemetry())


def test_a_failed_delivery_stops_the_next_publish(settings):
    publisher, _ = make_publisher(settings, fail_delivery=True)
    publisher.publish(telemetry(counter=0))  # accepted locally; the failure arrives in poll()
    with pytest.raises(PublishError, match="delivery failed"):
        publisher.publish(telemetry(counter=1))
    assert publisher.summary().failed == 1


def test_close_raises_if_a_delivery_failed(settings):
    publisher, _ = make_publisher(settings, fail_delivery=True)
    publisher.publish(telemetry())
    with pytest.raises(PublishError, match="delivery failed"):
        publisher.close()


def test_close_raises_if_messages_are_left_undelivered(settings):
    publisher, _ = make_publisher(settings, unflushable=7)
    publisher.publish(telemetry())
    with pytest.raises(PublishError, match="7 messages"):
        publisher.close()


def test_fatal_client_error_stops_publishing_but_a_temporary_one_does_not(settings):
    publisher, producer = make_publisher(settings)

    class Err:
        def __init__(self, fatal): self._fatal = fatal
        def fatal(self): return self._fatal
        def __str__(self): return "boom"

    producer.config["error_cb"](Err(fatal=False))
    publisher.publish(telemetry(counter=0))  # still fine
    producer.config["error_cb"](Err(fatal=True))
    with pytest.raises(PublishError, match="fatal Kafka error"):
        publisher.publish(telemetry(counter=1))


def test_close_flushes_with_the_configured_timeout(settings):
    publisher, producer = make_publisher(settings)
    publisher.publish(telemetry())
    publisher.close()
    assert producer.flushes == [settings.producer.flush_timeout_sec]


# --- Summary ---


def test_summary_shows_sent_versus_unique_when_events_are_duplicated(settings):
    publisher, _ = make_publisher(settings)
    event = telemetry(counter=0)
    for _ in range(2):  # the simulator's deliberate duplicate: same event_id sent twice
        publisher.publish(event)
    publisher.publish(telemetry(counter=1))
    summary = publisher.close()
    assert (summary.sent, summary.unique_events, summary.delivered) == (3, 2, 3)  # Kafka keeps both copies


def test_summary_reports_how_buses_spread_over_partitions(settings):
    publisher, _ = make_publisher(settings)
    buses = [f"BMTC_R{r}_{b:02d}" for r in (1, 2, 3) for b in range(1, 11)]
    for i, bus in enumerate(buses):
        publisher.publish(telemetry(bus, i))
    summary = publisher.close()
    assert sum(summary.keys_per_partition.values()) == 30
    assert sum(summary.per_partition.values()) == 30
    expected = {p: sum(1 for b in buses if partition_for_key(b, 3) == p) for p in (0, 1, 2)}
    reported = {p: n for (t, p), n in summary.keys_per_partition.items() if t == "vehicle-telemetry"}
    assert reported == {p: n for p, n in expected.items() if n}


def test_summary_text_names_the_counts(settings):
    publisher, _ = make_publisher(settings)
    publisher.publish(telemetry())
    text = publisher.close().format()
    assert "Sent: 1, unique events: 1, delivered: 1, failed: 0" in text and "vehicle-telemetry" in text
