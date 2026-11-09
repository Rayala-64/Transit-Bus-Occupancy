from __future__ import annotations

import pytest

from infra.kafka.create_topics import ExistingTopic, TopicSetupError, create_topics, plan_topics
from simulator.models.kafka_config import load_kafka_config


@pytest.fixture(scope="module")
def settings():
    return load_kafka_config("config/kafka_config.yaml", environ={})


def matching(settings) -> dict[str, ExistingTopic]:
    """Topics exactly as the config describes them."""
    return {
        t.name: ExistingTopic(t.partitions, t.replication_factor, t.to_topic_config()) for t in settings.topics
    }


def test_an_empty_broker_gets_every_topic_created(settings):
    plan = plan_topics(settings, {})
    assert [t.name for t in plan.create] == [t.name for t in settings.topics]
    assert not plan.alter and not plan.problems and not plan.unchanged


def test_running_again_changes_nothing(settings):
    plan = plan_topics(settings, matching(settings))
    assert not plan.create and not plan.alter and not plan.problems
    assert len(plan.unchanged) == 5


def test_only_the_missing_topic_is_created(settings):
    existing = matching(settings)
    del existing["alerts"]
    plan = plan_topics(settings, existing)
    assert [t.name for t in plan.create] == ["alerts"]


def test_changed_retention_is_updated_not_rejected(settings):
    existing = matching(settings)
    old = existing["predictions"]
    existing["predictions"] = ExistingTopic(old.partitions, old.replication_factor, {**old.configs, "retention.ms": "1000"})
    plan = plan_topics(settings, existing)
    assert plan.alter == {"predictions": {"retention.ms": str(12 * 3_600_000)}}
    assert not plan.problems


def test_a_missing_setting_is_added(settings):
    existing = matching(settings)
    old = existing["vehicle-telemetry"]
    configs = {k: v for k, v in old.configs.items() if k != "retention.bytes"}
    existing["vehicle-telemetry"] = ExistingTopic(old.partitions, old.replication_factor, configs)
    assert plan_topics(settings, existing).alter == {"vehicle-telemetry": {"retention.bytes": str(500 * 1024 * 1024)}}


def test_cleanup_policy_order_does_not_matter(settings):
    existing = matching(settings)
    old = existing["occupancy-state"]
    existing["occupancy-state"] = ExistingTopic(old.partitions, old.replication_factor, {**old.configs, "cleanup.policy": "delete,compact"})
    assert plan_topics(settings, existing).alter == {}


def test_a_different_partition_count_is_a_problem_and_is_not_altered(settings):
    existing = matching(settings)
    old = existing["passenger-flow"]
    existing["passenger-flow"] = ExistingTopic(6, old.replication_factor, old.configs)
    plan = plan_topics(settings, existing)
    assert len(plan.problems) == 1 and "6 partitions" in plan.problems[0] and "ordering" in plan.problems[0]


def test_a_different_replication_factor_is_a_problem(settings):
    existing = matching(settings)
    old = existing["alerts"]
    existing["alerts"] = ExistingTopic(old.partitions, 3, old.configs)
    assert "replication factor" in plan_topics(settings, existing).problems[0]


class FakeAdmin:
    """Enough of AdminClient to check that a problem stops everything."""

    def __init__(self, settings, partitions_for_alerts):
        self.settings = settings
        self.partitions_for_alerts = partitions_for_alerts
        self.created = []

    def list_topics(self, timeout=None):
        class Partition:
            replicas = [1]

        class Topic:
            def __init__(self, n):
                self.partitions = {i: Partition() for i in range(n)}
                self.error = None

        class Metadata:
            pass

        meta = Metadata()
        meta.topics = {t.name: Topic(self.partitions_for_alerts if t.name == "alerts" else t.partitions) for t in self.settings.topics}
        return meta

    def describe_configs(self, resources):
        from concurrent.futures import Future

        out = {}
        for resource in resources:
            future = Future()
            spec = self.settings.topic(resource.name)

            class Entry:
                def __init__(self, value): self.value = value

            future.set_result({k: Entry(v) for k, v in spec.to_topic_config().items()})
            out[resource] = future
        return out

    def create_topics(self, new_topics):
        self.created.extend(new_topics)
        return {}


class EmptyBrokerAdmin:
    """A fresh broker. Like the real client, it refuses to describe an empty list of resources."""

    def __init__(self):
        self.created = []

    def list_topics(self, timeout=None):
        class Metadata:
            topics = {}

        return Metadata()

    def describe_configs(self, resources):
        if not resources:
            raise ValueError("Expected non-empty list of ConfigResource objects")
        raise AssertionError("nothing exists yet, so nothing should be described")

    def create_topics(self, new_topics):
        from concurrent.futures import Future

        self.created.extend(t.topic for t in new_topics)
        done = {}
        for topic in new_topics:
            future = Future()
            future.set_result(None)
            done[topic.topic] = future
        return done


def test_a_fresh_broker_gets_all_five_topics_created(settings):
    admin = EmptyBrokerAdmin()
    plan = create_topics(settings, wait_sec=1, admin=admin)
    assert len(plan.create) == 5
    assert admin.created == [t.name for t in settings.topics]


def test_a_problem_raises_before_anything_is_changed(settings):
    admin = FakeAdmin(settings, partitions_for_alerts=5)
    with pytest.raises(TopicSetupError, match="alerts: has 5 partitions"):
        create_topics(settings, wait_sec=1, admin=admin)
    assert admin.created == []


def test_a_correct_broker_is_accepted_without_changes(settings):
    admin = FakeAdmin(settings, partitions_for_alerts=3)
    plan = create_topics(settings, wait_sec=1, admin=admin)
    assert len(plan.unchanged) == 5 and admin.created == []
