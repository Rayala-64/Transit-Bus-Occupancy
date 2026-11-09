"""TC-K01: KRaft broker and topic initialisation."""

from __future__ import annotations

from confluent_kafka.admin import ConfigResource

from infra.kafka.create_topics import create_topics

APPROVED = {"vehicle-telemetry", "passenger-flow", "occupancy-state", "predictions", "alerts"}


def test_tc_k01_all_five_topics_exist_with_three_partitions_and_one_replica(admin, kafka_settings):
    metadata = admin.list_topics(timeout=10)
    for spec in kafka_settings.topics:
        topic = metadata.topics[spec.name]
        assert topic.error is None
        assert len(topic.partitions) == 3, spec.name
        assert all(len(p.replicas) == 1 for p in topic.partitions.values()), spec.name


def test_tc_k01_every_partition_has_a_leader(admin, kafka_settings):
    metadata = admin.list_topics(timeout=10)
    for spec in kafka_settings.topics:
        for number, partition in metadata.topics[spec.name].partitions.items():
            assert partition.leader == 1, f"{spec.name}[{number}] leader is {partition.leader}"
            assert partition.isrs == [1]


def test_tc_k01_the_broker_has_no_unapproved_topics(admin):
    names = {n for n in admin.list_topics(timeout=10).topics if not n.startswith(("__", "test-"))}
    assert names == APPROVED


def test_tc_k01_retention_and_cleanup_settings_match_the_prd(admin, kafka_settings):
    resources = [ConfigResource(ConfigResource.Type.TOPIC, t.name) for t in kafka_settings.topics]
    for resource, future in admin.describe_configs(resources).items():
        actual = future.result()
        for key, value in kafka_settings.topic(resource.name).to_topic_config().items():
            if key == "cleanup.policy":
                assert set(actual[key].value.split(",")) == set(value.split(",")), resource.name
            else:
                assert actual[key].value == value, f"{resource.name} {key}"


def test_tc_k01_auto_topic_creation_is_off(admin):
    """A typo in a topic name must fail, not quietly create a sixth topic."""
    import pytest
    from confluent_kafka import KafkaException, Producer

    producer = Producer({"bootstrap.servers": "localhost:9092", "message.timeout.ms": 6000})
    errors = []
    producer.produce("typo-topic-that-must-not-exist", b"x", on_delivery=lambda err, msg: errors.append(err))
    producer.flush(15)
    assert errors and errors[0] is not None, "the message was accepted by a topic that should not exist"
    assert "typo-topic-that-must-not-exist" not in admin.list_topics(timeout=10).topics


def test_create_topics_is_safe_to_repeat_against_the_live_broker(admin, kafka_settings):  # `admin` skips if no broker
    plan = create_topics(kafka_settings, wait_sec=10)
    assert not plan.create and not plan.alter and not plan.problems
