"""Validated Kafka configuration, loaded from config/kafka_config.yaml.

Strict like the simulation config: an unknown key is an error, so a typo cannot
silently fall back to a default. Kafka settings live here, apart from the
producer code, so the topic list exists in exactly one place.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

import yaml
from pydantic import Field, PositiveInt, model_validator

from simulator.models.config import StrictModel

BOOTSTRAP_ENV_VAR = "KAFKA_BOOTSTRAP_SERVERS"
MS_PER_HOUR = 3_600_000
BYTES_PER_MB = 1024 * 1024


class ProducerSettings(StrictModel):
    client_id: str
    acks: Literal["all", "1", "0"]
    enable_idempotence: bool
    max_in_flight: PositiveInt
    retries: int = Field(ge=0)
    delivery_timeout_ms: PositiveInt
    linger_ms: int = Field(ge=0)
    batch_size: PositiveInt
    compression_type: Literal["none", "gzip", "snappy", "lz4", "zstd"]
    partitioner: str
    flush_timeout_sec: PositiveInt

    @model_validator(mode="after")
    def idempotence_rules_are_met(self) -> ProducerSettings:
        if self.enable_idempotence and self.acks != "all":
            raise ValueError("enable_idempotence needs acks=all")
        if self.enable_idempotence and self.max_in_flight > 5:
            raise ValueError("enable_idempotence allows at most 5 requests in flight")
        return self

    def to_client_config(self, bootstrap_servers: str) -> dict[str, str | int | bool]:
        """The settings in the names confluent-kafka (librdkafka) expects."""
        return {
            "bootstrap.servers": bootstrap_servers,
            "client.id": self.client_id,
            "acks": self.acks,
            "enable.idempotence": self.enable_idempotence,
            "max.in.flight.requests.per.connection": self.max_in_flight,
            "retries": self.retries,
            "delivery.timeout.ms": self.delivery_timeout_ms,
            "linger.ms": self.linger_ms,
            "batch.size": self.batch_size,
            "compression.type": self.compression_type,
            "partitioner": self.partitioner,
        }


class ConsumerGroups(StrictModel):
    spark: str
    fastapi: str
    demo: str


class DemoConsumerSettings(StrictModel):
    session_timeout_ms: int = Field(ge=6000)  # the broker's default minimum
    heartbeat_interval_ms: PositiveInt
    assignment_strategy: Literal["cooperative-sticky", "range", "roundrobin"]

    @model_validator(mode="after")
    def heartbeat_is_well_inside_the_session(self) -> DemoConsumerSettings:
        if self.heartbeat_interval_ms * 3 > self.session_timeout_ms:
            raise ValueError("heartbeat_interval_ms should be at most a third of session_timeout_ms")
        return self


class TopicSpec(StrictModel):
    name: str = Field(pattern=r"^[a-z][a-z0-9-]*$")
    event_type: str | None = None  # set only for topics the simulator writes
    key_field: Literal["vehicle_id", "route_id"]
    partitions: PositiveInt
    replication_factor: PositiveInt
    cleanup_policy: Literal["delete", "compact,delete"]
    retention_hours: PositiveInt
    retention_mb: PositiveInt | None = None

    def to_topic_config(self) -> dict[str, str]:
        """Topic-level settings as Kafka expects them (all values are strings)."""
        config = {
            "cleanup.policy": self.cleanup_policy,
            "retention.ms": str(self.retention_hours * MS_PER_HOUR),
        }
        if self.retention_mb is not None:
            config["retention.bytes"] = str(self.retention_mb * BYTES_PER_MB)
        return config


class KafkaSettings(StrictModel):
    bootstrap_servers: str
    producer: ProducerSettings
    consumer_groups: ConsumerGroups
    demo_consumer: DemoConsumerSettings
    topics: list[TopicSpec] = Field(min_length=1)

    @model_validator(mode="after")
    def topics_are_unique(self) -> KafkaSettings:
        names = [topic.name for topic in self.topics]
        if len(set(names)) != len(names):
            raise ValueError("duplicate topic name in config")
        event_types = [t.event_type for t in self.topics if t.event_type]
        if len(set(event_types)) != len(event_types):
            raise ValueError("two topics claim the same event_type")
        return self

    def topic(self, name: str) -> TopicSpec:
        for topic in self.topics:
            if topic.name == name:
                return topic
        raise KeyError(f"no topic named {name!r} in the Kafka config")

    def topic_for_event(self, event_type: str) -> TopicSpec:
        """The topic the simulator writes this kind of event to."""
        for topic in self.topics:
            if topic.event_type == event_type:
                return topic
        raise KeyError(f"no topic is configured for event type {event_type!r}")


def load_kafka_config(path: str | Path, environ: dict[str, str] | None = None) -> KafkaSettings:
    """Load the YAML file. KAFKA_BOOTSTRAP_SERVERS, if set, replaces the address."""
    with Path(path).open(encoding="utf-8") as handle:
        settings = KafkaSettings.model_validate(yaml.safe_load(handle))
    override = (os.environ if environ is None else environ).get(BOOTSTRAP_ENV_VAR, "").strip()
    return settings.model_copy(update={"bootstrap_servers": override}) if override else settings
