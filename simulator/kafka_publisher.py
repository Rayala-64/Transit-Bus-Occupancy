"""Publishes simulator events to Kafka.

Data flow:  event -> topic by event_type -> key = vehicle_id -> JSON bytes -> producer.

The publisher is a "sink": SimulationController calls publisher.publish(event) for
every event, exactly like the console printer used in dry-run mode.

Reliability, in three layers (Phase 2 PRD section 6.1):
  1. The producer is idempotent (acks=all + enable.idempotence). A retry after a
     network timeout cannot write the same batch twice.
  2. It does NOT remove duplicates the simulator creates on purpose: those are
     separate produce() calls with the same event_id, so Kafka stores both.
     Removing them is Spark's job (dropDuplicates on event_id).
  3. Failures are not hidden. If Kafka permanently fails to accept a message, the
     next publish() raises PublishError and the simulation stops, instead of
     carrying on and silently losing data.
"""

from __future__ import annotations

import logging
import time
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from confluent_kafka import KafkaError, KafkaException, Message, Producer

from simulator.event_generator import Event
from simulator.models.kafka_config import KafkaSettings

logger = logging.getLogger(__name__)

ProducerFactory = Callable[[dict[str, Any]], Any]
_BUFFER_FULL_WAIT_SEC = 0.1


class PublishError(Exception):
    """Kafka could not accept or deliver a message."""


# --- Which partition does a key land on? ---


def murmur2(data: bytes) -> int:
    """Kafka's murmur2 hash (a port of org.apache.kafka.common.utils.Utils.murmur2).

    Returns the signed 32-bit result, as Java does.
    """
    mask = 0xFFFFFFFF
    m, r = 0x5BD1E995, 24
    length = len(data)
    h = (0x9747B28C ^ length) & mask

    for start in range(0, length - length % 4, 4):
        k = int.from_bytes(data[start : start + 4], "little")
        k = (k * m) & mask
        k ^= k >> r
        k = (k * m) & mask
        h = ((h * m) & mask) ^ k

    tail = length - length % 4
    remaining = length % 4
    if remaining == 3:
        h ^= data[tail + 2] << 16
    if remaining >= 2:
        h ^= data[tail + 1] << 8
    if remaining >= 1:
        h ^= data[tail]
        h = (h * m) & mask

    h ^= h >> 13
    h = (h * m) & mask
    h ^= h >> 15
    return h - (1 << 32) if h >= 1 << 31 else h


def partition_for_key(key: str | bytes, num_partitions: int) -> int:
    """The partition Kafka picks for a key: (murmur2(key) & 0x7fffffff) % partitions.

    The PRD writes abs(murmur2(key)); Kafka uses the bit mask instead. They agree
    for every key except the single hash value -2**31, where abs() would stay negative.
    """
    data = key.encode("utf-8") if isinstance(key, str) else key
    return (murmur2(data) & 0x7FFFFFFF) % num_partitions


# --- Bookkeeping ---


@dataclass(frozen=True)
class DeliveryRecord:
    """Kafka's confirmation for one message."""

    topic: str
    key: str
    partition: int
    offset: int


@dataclass(frozen=True)
class PublishSummary:
    sent: int  # messages handed to the producer
    delivered: int  # messages Kafka confirmed
    failed: int
    unique_events: int  # distinct event_ids: sent minus deliberate duplicates
    per_partition: dict[tuple[str, int], int]  # (topic, partition) -> messages
    keys_per_partition: dict[tuple[str, int], int]  # (topic, partition) -> distinct keys

    def format(self) -> str:
        lines = [
            f"Sent: {self.sent}, unique events: {self.unique_events}, "
            f"delivered: {self.delivered}, failed: {self.failed}"
        ]
        for topic in sorted({topic for topic, _ in self.per_partition}):
            counts = {p: n for (t, p), n in sorted(self.per_partition.items()) if t == topic}
            buses = {p: n for (t, p), n in sorted(self.keys_per_partition.items()) if t == topic}
            lines.append(f"  {topic}: messages per partition {counts}, distinct keys per partition {buses}")
        return "\n".join(lines)


class KafkaPublisher:
    def __init__(
        self,
        settings: KafkaSettings,
        producer_factory: ProducerFactory = Producer,
        on_delivery: Callable[[DeliveryRecord], None] | None = None,
    ) -> None:
        self._settings = settings
        self._on_delivery = on_delivery
        client_config = settings.producer.to_client_config(settings.bootstrap_servers)
        client_config["error_cb"] = self._on_client_error
        self._producer = producer_factory(client_config)

        self._sent = 0
        self._delivered = 0
        self._failed = 0
        self._event_ids: set[str] = set()
        self._per_partition: Counter[tuple[str, int]] = Counter()
        self._keys: defaultdict[tuple[str, int], set[str]] = defaultdict(set)
        self._first_error: str | None = None

    def check_connection(self, timeout_sec: float = 5) -> None:
        """Fail now, with a clear message, if no broker answers (instead of after the 30 s delivery timeout)."""
        try:
            self._producer.list_topics(timeout=timeout_sec)
        except KafkaException as error:
            raise PublishError(
                f"no Kafka broker answered at {self._settings.bootstrap_servers}. Is it running? Try: docker compose up -d"
            ) from error

    # --- Sink ---

    def publish(self, event: Event) -> None:
        """Send one event. Never waits for the broker unless the local buffer is full."""
        self._raise_if_failed()
        topic = self._settings.topic_for_event(event.event_type)
        key = str(getattr(event, topic.key_field))
        # No custom Kafka timestamp: the broker then records the real send time. The simulated
        # event time is inside the JSON, and Spark uses that. Kafka 4.x rejects a message dated
        # more than 1 hour ahead of its own clock, and the simulated clock is not real UTC (B12).
        self._produce(
            topic=topic.name,
            key=key.encode("utf-8"),
            value=event.model_dump_json().encode("utf-8"),
        )
        self._sent += 1
        self._event_ids.add(event.event_id)
        self._producer.poll(0)  # runs delivery callbacks that are ready

    def _produce(self, topic: str, key: bytes, value: bytes) -> None:
        """produce() raises BufferError when the local queue is full. Wait for room, then retry."""
        deadline = time.monotonic() + self._settings.producer.delivery_timeout_ms / 1000
        while True:
            try:
                self._producer.produce(topic, value=value, key=key, on_delivery=self._on_message_delivery)
                return
            except BufferError:
                if time.monotonic() > deadline:
                    raise PublishError("the producer queue stayed full: Kafka is not accepting messages") from None
                self._producer.poll(_BUFFER_FULL_WAIT_SEC)  # lets delivery callbacks free queue space
                self._raise_if_failed()

    # --- Callbacks (run inside poll() and flush(), on the calling thread) ---

    def _on_message_delivery(self, error: KafkaError | None, message: Message) -> None:
        if error is not None:
            self._failed += 1
            self._first_error = self._first_error or f"delivery failed: {error}"
            logger.error("delivery failed for key %s: %s", message.key(), error)
            return
        key = message.key().decode("utf-8")
        topic, partition = message.topic(), message.partition()
        self._delivered += 1
        self._per_partition[(topic, partition)] += 1
        self._keys[(topic, partition)].add(key)
        if self._on_delivery is not None:
            self._on_delivery(DeliveryRecord(topic, key, partition, message.offset()))

    def _on_client_error(self, error: KafkaError) -> None:
        """Broker-level errors. Most are temporary (the client reconnects); only fatal ones stop us."""
        if error.fatal():
            self._first_error = self._first_error or f"fatal Kafka error: {error}"
            logger.error("fatal Kafka error: %s", error)
        else:
            logger.warning("Kafka client error (will retry): %s", error)

    def _raise_if_failed(self) -> None:
        if self._first_error is not None:
            raise PublishError(self._first_error)

    # --- Finishing ---

    def flush(self, timeout_sec: float | None = None) -> int:
        """Wait for outstanding messages. Returns how many are still undelivered."""
        timeout = self._settings.producer.flush_timeout_sec if timeout_sec is None else timeout_sec
        return int(self._producer.flush(timeout))

    def close(self) -> PublishSummary:
        """Flush, then report. Raises PublishError if anything was lost."""
        remaining = self.flush()
        self._raise_if_failed()
        if remaining:
            raise PublishError(f"{remaining} messages were not delivered before the flush timeout")
        return self.summary()

    def summary(self) -> PublishSummary:
        return PublishSummary(
            sent=self._sent,
            delivered=self._delivered,
            failed=self._failed,
            unique_events=len(self._event_ids),
            per_partition=dict(self._per_partition),
            keys_per_partition={slot: len(keys) for slot, keys in self._keys.items()},
        )
