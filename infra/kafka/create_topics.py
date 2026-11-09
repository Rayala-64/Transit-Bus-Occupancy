"""Creates the Kafka topics described in config/kafka_config.yaml.

Safe to run again and again:
  - a missing topic is created;
  - an existing topic with the right partitions is left alone, and only its
    retention-type settings are updated if they differ;
  - an existing topic with the wrong PARTITION COUNT or REPLICATION FACTOR is an
    error and nothing is changed. Changing the partition count would re-map every
    key to a different partition and break per-vehicle ordering (Phase 2 PRD
    section 3). Delete the data volume to start again: docker compose down -v

Usage:  python -m infra.kafka.create_topics [--config PATH] [--wait-sec 60]
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from confluent_kafka import KafkaException
from confluent_kafka.admin import AdminClient, AlterConfigOpType, ConfigEntry, ConfigResource, NewTopic

from simulator.models.kafka_config import KafkaSettings, TopicSpec, load_kafka_config

logger = logging.getLogger(__name__)

DEFAULT_CONFIG = Path(__file__).resolve().parents[2] / "config" / "kafka_config.yaml"
# Only the settings we manage are compared. The broker adds many others of its own.
MANAGED_SETTINGS = ("cleanup.policy", "retention.ms", "retention.bytes")


class TopicSetupError(Exception):
    """A topic exists but does not match the config in a way we refuse to change."""


@dataclass(frozen=True)
class ExistingTopic:
    partitions: int
    replication_factor: int
    configs: dict[str, str]


@dataclass
class TopicPlan:
    create: list[TopicSpec] = field(default_factory=list)
    alter: dict[str, dict[str, str]] = field(default_factory=dict)  # topic -> settings to set
    unchanged: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


def _same_setting(name: str, wanted: str, actual: str | None) -> bool:
    if actual is None:
        return False
    if name == "cleanup.policy":  # the broker may list the policies in another order
        return set(wanted.split(",")) == set(actual.split(","))
    return wanted == actual


def plan_topics(settings: KafkaSettings, existing: dict[str, ExistingTopic]) -> TopicPlan:
    """Decide what to do. Pure function: no Kafka needed, so it is easy to test."""
    plan = TopicPlan()
    for spec in settings.topics:
        found = existing.get(spec.name)
        if found is None:
            plan.create.append(spec)
            continue
        if found.partitions != spec.partitions:
            plan.problems.append(
                f"{spec.name}: has {found.partitions} partitions, config says {spec.partitions}. "
                "Changing the partition count breaks per-vehicle ordering."
            )
        if found.replication_factor != spec.replication_factor:
            plan.problems.append(
                f"{spec.name}: replication factor is {found.replication_factor}, config says {spec.replication_factor}."
            )
        wanted = spec.to_topic_config()
        differing = {k: v for k, v in wanted.items() if not _same_setting(k, v, found.configs.get(k))}
        if differing:
            plan.alter[spec.name] = differing
        elif not plan.problems:
            plan.unchanged.append(spec.name)
    return plan


# --- Talking to the broker ---


def wait_for_broker(admin: AdminClient, wait_sec: float) -> None:
    """Retry until the broker answers. A freshly started container needs a few seconds."""
    deadline = time.monotonic() + wait_sec
    while True:
        try:
            admin.list_topics(timeout=5)
            return
        except KafkaException as error:
            if time.monotonic() > deadline:
                raise TopicSetupError(
                    f"no Kafka broker answered within {wait_sec:.0f} s. Is it running? Try: docker compose up -d"
                ) from error
            logger.info("waiting for the broker...")
            time.sleep(2)


def fetch_existing(admin: AdminClient, names: list[str]) -> dict[str, ExistingTopic]:
    metadata = admin.list_topics(timeout=10)
    present = [name for name in names if name in metadata.topics and not metadata.topics[name].error]
    if not present:  # a fresh broker: the real client refuses to describe an empty list
        return {}
    resources = [ConfigResource(ConfigResource.Type.TOPIC, name) for name in present]
    described = {resource.name: future.result() for resource, future in admin.describe_configs(resources).items()}
    existing = {}
    for name in present:
        partitions = metadata.topics[name].partitions
        existing[name] = ExistingTopic(
            partitions=len(partitions),
            replication_factor=len(partitions[0].replicas) if partitions else 0,
            configs={key: entry.value for key, entry in described[name].items() if key in MANAGED_SETTINGS},
        )
    return existing


def apply_plan(admin: AdminClient, plan: TopicPlan) -> None:
    if plan.create:
        new_topics = [
            NewTopic(s.name, num_partitions=s.partitions, replication_factor=s.replication_factor, config=s.to_topic_config())
            for s in plan.create
        ]
        for name, future in admin.create_topics(new_topics).items():
            future.result()
            logger.info("created %s", name)
    if plan.alter:
        resources = [
            ConfigResource(
                ConfigResource.Type.TOPIC,
                name,
                incremental_configs=[
                    ConfigEntry(key, value, incremental_operation=AlterConfigOpType.SET) for key, value in changes.items()
                ],
            )
            for name, changes in plan.alter.items()
        ]
        for resource, future in admin.incremental_alter_configs(resources).items():
            future.result()
            logger.info("updated settings of %s: %s", resource.name, plan.alter[resource.name])


def create_topics(settings: KafkaSettings, wait_sec: float = 60, admin: AdminClient | None = None) -> TopicPlan:
    admin = admin or AdminClient({"bootstrap.servers": settings.bootstrap_servers})
    wait_for_broker(admin, wait_sec)
    plan = plan_topics(settings, fetch_existing(admin, [t.name for t in settings.topics]))
    if plan.problems:
        raise TopicSetupError("; ".join(plan.problems) + " Nothing was changed. To start clean: docker compose down -v")
    apply_plan(admin, plan)
    return plan


def describe_topics(settings: KafkaSettings, admin: AdminClient | None = None) -> str:
    """A table of what the broker really has: partitions, replicas and each partition's leader."""
    admin = admin or AdminClient({"bootstrap.servers": settings.bootstrap_servers})
    metadata = admin.list_topics(timeout=10)
    lines = [f"{'topic':<20}{'partitions':>11}{'replicas':>9}  leaders (partition:broker)"]
    for spec in settings.topics:
        topic = metadata.topics[spec.name]
        leaders = " ".join(f"{p}:{topic.partitions[p].leader}" for p in sorted(topic.partitions))
        replicas = len(topic.partitions[0].replicas) if topic.partitions else 0
        lines.append(f"{spec.name:<20}{len(topic.partitions):>11}{replicas:>9}  {leaders}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Create the Kafka topics from config/kafka_config.yaml.")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--wait-sec", type=float, default=60, help="how long to wait for the broker")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(message)s")

    settings = load_kafka_config(args.config)
    try:
        plan = create_topics(settings, args.wait_sec)
    except TopicSetupError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    print(describe_topics(settings))
    print(f"\ncreated: {len(plan.create)}, updated: {len(plan.alter)}, already correct: {len(plan.unchanged)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
