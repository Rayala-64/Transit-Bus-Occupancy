
"""
MODULE: simulator/kafka_config.py

PURPOSE:
Defines and validates the Kafka configuration used throughout
the simulation and streaming pipeline.

CORE RESPONSIBILITIES:
1. Load Kafka settings from config/kafka_config.yaml.
2. Validate producer, consumer-group and topic configurations.
3. Enforce important Kafka producer idempotence constraints.
4. Ensure topic names and event-type mappings are unique.
5. Convert application settings into formats expected by Kafka.
6. Support environment-variable overrides for the broker address.

MAIN CONFIGURATION MODELS:
- ProducerSettings: Kafka producer delivery, batching, compression
  and idempotence settings.
- ConsumerGroups: Consumer group IDs for Spark, FastAPI and demo.
- DemoConsumerSettings: Session timeout, heartbeat and assignment
  strategy for the demo consumer.
- TopicSpec: Topic name, event mapping, partitioning and retention.
- KafkaSettings: Root configuration containing all Kafka settings.

IMPORTANT DESIGN DECISIONS:
- StrictModel rejects unknown configuration keys, preventing
  misspelled settings from silently going unnoticed.
- Topic definitions are maintained in one central YAML file.
- Producer idempotence settings are validated for compatibility.
- Topic names and event types must be unique.
- KAFKA_BOOTSTRAP_SERVERS can override the YAML broker address.

DEPENDENCIES:
- PyYAML: Reads the YAML configuration file.
- Pydantic: Validates configuration fields and constraints.
- simulator.models.config.StrictModel: Provides strict validation.

This module defines configuration and validation logic.
It does not directly create Kafka topics or publish messages.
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
    """
    Defines Kafka producer configuration.

    Controls message acknowledgement, retries, idempotence,
    batching, compression and delivery timeouts.

    Pydantic validates the individual settings, while the
    model validator enforces compatibility rules for
    idempotent message delivery.
    """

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
        """
    Validates Kafka producer settings after field validation.

    When idempotence is enabled:
    - Acknowledgement level must be 'all'.
    - Maximum in-flight requests must not exceed 5.

    Raises:
        ValueError: If the producer settings violate these rules.
    """
         
        if self.enable_idempotence and self.acks != "all":
            raise ValueError("enable_idempotence needs acks=all")
        if self.enable_idempotence and self.max_in_flight > 5:
            raise ValueError("enable_idempotence allows at most 5 requests in flight")
        return self

    def to_client_config(self, bootstrap_servers: str) -> dict[str, str | int | bool]:
        """
    Converts validated producer settings into the configuration
    dictionary expected by the confluent-kafka client.

    Args:
        bootstrap_servers: Kafka broker address.

    Returns:
        Dictionary containing librdkafka-compatible producer settings.
    """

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

    """
    Defines the Kafka consumer group IDs used by different
    application components, including Spark, FastAPI and demo.
    """



class DemoConsumerSettings(StrictModel):
    """
    Defines consumer liveness and partition assignment settings.

    Includes session timeout, heartbeat interval and the
    partition assignment strategy used by the demo consumer.
    """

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
        """
    Converts topic retention and cleanup settings into
    Kafka-compatible topic configuration values.

    Converts:
    - Retention hours into milliseconds.
    - Optional retention MB into bytes.

    Returns:
        Dictionary of Kafka topic configuration properties.
    """

        config = {
            "cleanup.policy": self.cleanup_policy,
            "retention.ms": str(self.retention_hours * MS_PER_HOUR),
        }
        if self.retention_mb is not None:
            config["retention.bytes"] = str(self.retention_mb * BYTES_PER_MB)
        return config


class KafkaSettings(StrictModel):
    """
    Root configuration model for the Kafka infrastructure.

    Combines producer settings, consumer group identifiers,
    demo consumer settings and all configured Kafka topics.

    Validates uniqueness of topic names and event-type mappings
    and provides methods to retrieve topic specifications.
    """
    bootstrap_servers: str
    producer: ProducerSettings
    consumer_groups: ConsumerGroups
    demo_consumer: DemoConsumerSettings
    topics: list[TopicSpec] = Field(min_length=1)

    @model_validator(mode="after")
    def topics_are_unique(self) -> KafkaSettings:
        """
    Ensures that every configured topic name and non-empty
    event-type mapping is unique.

    Raises:
        ValueError: If duplicate topic names or event types exist.
    """

        names = [topic.name for topic in self.topics]
        if len(set(names)) != len(names):
            raise ValueError("duplicate topic name in config")
        event_types = [t.event_type for t in self.topics if t.event_type]
        if len(set(event_types)) != len(event_types):
            raise ValueError("two topics claim the same event_type")
        return self

    def topic(self, name: str) -> TopicSpec:
        """
    Retrieves a topic specification using its Kafka topic name.

    Raises:
        KeyError: If the requested topic is not configured.
    """

        for topic in self.topics:
            if topic.name == name:
                return topic
        raise KeyError(f"no topic named {name!r} in the Kafka config")

    def topic_for_event(self, event_type: str) -> TopicSpec:
        """
    Finds the Kafka topic associated with a simulator event type.

    Raises:
        KeyError: If no configured topic matches the event type.
    """
        for topic in self.topics:
            if topic.event_type == event_type:
                return topic
        raise KeyError(f"no topic is configured for event type {event_type!r}")


def load_kafka_config(path: str | Path, environ: dict[str, str] | None = None) -> KafkaSettings:
    """
    Loads and validates Kafka configuration from a YAML file.

    Parses the YAML content into a KafkaSettings model and
    optionally overrides the broker address using the
    KAFKA_BOOTSTRAP_SERVERS environment variable.

    Args:
        path: Path to the Kafka YAML configuration file.
        environ: Optional environment mapping, useful for testing.
                 If omitted, the current process environment is used.

    Returns:
        Validated KafkaSettings instance.

    Raises:
        FileNotFoundError: If the configuration file does not exist.
        ValueError: If YAML content or configuration validation fails.
    """

    with Path(path).open(encoding="utf-8") as handle:
        settings = KafkaSettings.model_validate(yaml.safe_load(handle))
    override = (os.environ if environ is None else environ).get(BOOTSTRAP_ENV_VAR, "").strip()
    return settings.model_copy(update={"bootstrap_servers": override}) if override else settings
