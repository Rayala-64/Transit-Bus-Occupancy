from __future__ import annotations

from copy import deepcopy
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from simulator.models.kafka_config import KafkaSettings, load_kafka_config

CONFIG_PATH = Path("config/kafka_config.yaml")
APPROVED_TOPICS = {"vehicle-telemetry", "passenger-flow", "occupancy-state", "predictions", "alerts"}


@pytest.fixture
def raw():
    return yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def settings() -> KafkaSettings:
    return load_kafka_config(CONFIG_PATH, environ={})


# --- The shipped file ---


def test_exactly_the_five_approved_topics_exist(settings):
    assert {t.name for t in settings.topics} == APPROVED_TOPICS
    assert len(settings.topics) == 5


def test_every_topic_has_three_partitions_and_one_replica(settings):
    assert all(t.partitions == 3 and t.replication_factor == 1 for t in settings.topics)


def test_consumer_group_names_follow_amendment_b2(settings):
    groups = settings.consumer_groups
    assert (groups.spark, groups.fastapi, groups.demo) == ("spark-transit-pipeline", "fastapi-live", "spark-occupancy-demo")


def test_keys_follow_the_prd(settings):
    assert {t.name: t.key_field for t in settings.topics} == {
        "vehicle-telemetry": "vehicle_id",
        "passenger-flow": "vehicle_id",
        "occupancy-state": "vehicle_id",
        "predictions": "vehicle_id",
        "alerts": "route_id",
    }


def test_retention_follows_the_prd(settings):
    day = 24 * 3_600_000
    assert settings.topic("vehicle-telemetry").to_topic_config() == {
        "cleanup.policy": "delete", "retention.ms": str(day), "retention.bytes": str(500 * 1024 * 1024),
    }
    assert settings.topic("occupancy-state").to_topic_config() == {
        "cleanup.policy": "compact,delete", "retention.ms": str(12 * 3_600_000),
    }
    assert settings.topic("alerts").to_topic_config()["retention.ms"] == str(48 * 3_600_000)
    assert settings.topic("predictions").to_topic_config()["retention.ms"] == str(12 * 3_600_000)


def test_only_the_two_simulator_topics_have_an_event_type(settings):
    assert {t.name: t.event_type for t in settings.topics if t.event_type} == {
        "vehicle-telemetry": "VEHICLE_TELEMETRY",
        "passenger-flow": "PASSENGER_FLOW",
    }


def test_events_are_routed_to_their_topics(settings):
    assert settings.topic_for_event("VEHICLE_TELEMETRY").name == "vehicle-telemetry"
    assert settings.topic_for_event("PASSENGER_FLOW").name == "passenger-flow"
    with pytest.raises(KeyError):
        settings.topic_for_event("SOMETHING_ELSE")


def test_unknown_topic_is_reported(settings):
    with pytest.raises(KeyError, match="nope"):
        settings.topic("nope")


def test_producer_client_config_is_the_idempotent_setup(settings):
    config = settings.producer.to_client_config(settings.bootstrap_servers)
    assert config["acks"] == "all" and config["enable.idempotence"] is True
    assert config["partitioner"] == "murmur2_random"  # not librdkafka's CRC32 default (B1)
    assert config["max.in.flight.requests.per.connection"] <= 5
    assert config["compression.type"] == "lz4" and config["linger.ms"] == 10
    assert config["bootstrap.servers"] == "localhost:9092"


# --- Address override ---


def test_environment_variable_replaces_the_address():
    loaded = load_kafka_config(CONFIG_PATH, environ={"KAFKA_BOOTSTRAP_SERVERS": "broker:19092"})
    assert loaded.bootstrap_servers == "broker:19092"


def test_blank_environment_variable_is_ignored():
    assert load_kafka_config(CONFIG_PATH, environ={"KAFKA_BOOTSTRAP_SERVERS": "  "}).bootstrap_servers == "localhost:9092"


# --- Bad config fails loudly ---


def test_unknown_key_is_rejected(raw):
    raw["producer"]["acks_typo"] = 1
    with pytest.raises(ValidationError):
        KafkaSettings.model_validate(raw)


def test_idempotence_without_acks_all_is_rejected(raw):
    raw["producer"]["acks"] = "1"
    with pytest.raises(ValidationError, match="acks=all"):
        KafkaSettings.model_validate(raw)


def test_idempotence_with_too_many_requests_in_flight_is_rejected(raw):
    raw["producer"]["max_in_flight"] = 6
    with pytest.raises(ValidationError, match="at most 5"):
        KafkaSettings.model_validate(raw)


def test_without_idempotence_the_other_rules_do_not_apply(raw):
    raw["producer"].update({"enable_idempotence": False, "acks": "1", "max_in_flight": 10})
    assert KafkaSettings.model_validate(raw).producer.acks == "1"


def test_duplicate_topic_name_is_rejected(raw):
    raw["topics"].append(deepcopy(raw["topics"][0]))
    with pytest.raises(ValidationError, match="duplicate topic"):
        KafkaSettings.model_validate(raw)


def test_two_topics_with_one_event_type_are_rejected(raw):
    raw["topics"][1]["event_type"] = raw["topics"][0]["event_type"]
    with pytest.raises(ValidationError, match="event_type"):
        KafkaSettings.model_validate(raw)


@pytest.mark.parametrize("field,value", [("partitions", 0), ("replication_factor", 0), ("retention_hours", 0), ("name", "Bad_Name")])
def test_bad_topic_values_are_rejected(raw, field, value):
    raw["topics"][0][field] = value
    with pytest.raises(ValidationError):
        KafkaSettings.model_validate(raw)


def test_session_timeout_below_the_broker_minimum_is_rejected(raw):
    raw["demo_consumer"]["session_timeout_ms"] = 3000
    with pytest.raises(ValidationError):
        KafkaSettings.model_validate(raw)


def test_heartbeat_must_be_well_inside_the_session(raw):
    raw["demo_consumer"]["heartbeat_interval_ms"] = 5000
    with pytest.raises(ValidationError, match="heartbeat"):
        KafkaSettings.model_validate(raw)


def test_models_are_frozen(settings):
    with pytest.raises(ValidationError):
        settings.bootstrap_servers = "elsewhere:9092"
