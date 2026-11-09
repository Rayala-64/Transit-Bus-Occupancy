"""Live demo of Kafka consumer groups and partition rebalancing (Phase 2 PRD section 5.2).

Run it in several terminals with the same group and watch Kafka move the partitions:

    Terminal 1:  python -m tools.demo_consumer_group --name c1      -> owns [0, 1, 2]
    Terminal 2:  python -m tools.demo_consumer_group --name c2      -> c1 keeps some, c2 gets some
    Terminal 3:  python -m tools.demo_consumer_group --name c3      -> one partition each
    Ctrl+C in terminal 3 (a clean leave)                            -> its partition moves at once
    Kill terminal 3's process instead (a crash)                     -> moves after about 6 s
                                                                       (session.timeout.ms)

Cooperative-sticky assignment: a consumer keeps the partitions it already has, and only the
partitions that must move are revoked. A plain "range" assignment would stop everybody first.

Group inspection while it runs:
    docker compose exec kafka /opt/kafka/bin/kafka-consumer-groups.sh \
        --bootstrap-server localhost:9092 --describe --group spark-occupancy-demo
"""

from __future__ import annotations

import argparse
import sys
import threading
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from confluent_kafka import Consumer, KafkaError, TopicPartition

from simulator.models.kafka_config import KafkaSettings, load_kafka_config

DEFAULT_CONFIG = Path(__file__).resolve().parent.parent / "config" / "kafka_config.yaml"
DEFAULT_TOPIC = "vehicle-telemetry"


@dataclass(frozen=True)
class RebalanceEvent:
    seconds: float  # since the member was created
    kind: str  # ASSIGNED, REVOKED or LOST
    partitions: tuple[int, ...]  # the partitions that moved in this step
    owned: tuple[int, ...]  # everything the member owns afterwards


class GroupMember:
    """One consumer in a group, polling on its own thread. Used by the CLI and by the tests."""

    def __init__(
        self,
        settings: KafkaSettings,
        name: str,
        topic: str = DEFAULT_TOPIC,
        group_id: str | None = None,
        emit: Callable[[str], None] = print,
    ) -> None:
        self.name = name
        self._topic = topic
        self._emit = emit
        self._started_at = time.monotonic()
        self._lock = threading.Lock()
        self._owned: set[int] = set()
        self.events: list[RebalanceEvent] = []
        self.messages = Counter()  # partition -> messages read
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

        demo = settings.demo_consumer
        self._consumer = Consumer(
            {
                "bootstrap.servers": settings.bootstrap_servers,
                "group.id": group_id or settings.consumer_groups.demo,
                "client.id": name,
                "partition.assignment.strategy": demo.assignment_strategy,
                "session.timeout.ms": demo.session_timeout_ms,
                "heartbeat.interval.ms": demo.heartbeat_interval_ms,
                "auto.offset.reset": "earliest",
            }
        )

    @property
    def owned(self) -> frozenset[int]:
        with self._lock:
            return frozenset(self._owned)

    def start(self) -> None:
        self._consumer.subscribe(
            [self._topic], on_assign=self._on_assign, on_revoke=self._on_revoke, on_lost=self._on_lost
        )
        self._thread = threading.Thread(target=self._run, name=f"member-{self.name}", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Leave the group cleanly (like Ctrl+C): the group is told at once, so partitions move at once."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=15)
        self._consumer.close()

    # --- Rebalance callbacks (cooperative protocol: they list only the partitions that move) ---

    def _record(self, kind: str, partitions: list[TopicPartition], change: Callable[[set[int], set[int]], None]) -> None:
        moved = {p.partition for p in partitions}
        if not moved:
            return  # the cooperative protocol calls back even when nothing changed for this member
        with self._lock:
            change(self._owned, moved)
            event = RebalanceEvent(
                time.monotonic() - self._started_at, kind, tuple(sorted(moved)), tuple(sorted(self._owned))
            )
            self.events.append(event)
        self._emit(
            f"[{event.seconds:6.2f}s] {self.name:<10} {kind:<9} {list(event.partitions)}  ->  owns {list(event.owned)}"
        )

    def _on_assign(self, consumer, partitions):
        self._record("ASSIGNED", partitions, lambda owned, moved: owned.update(moved))

    def _on_revoke(self, consumer, partitions):
        self._record("REVOKED", partitions, lambda owned, moved: owned.difference_update(moved))

    def _on_lost(self, consumer, partitions):
        self._record("LOST", partitions, lambda owned, moved: owned.clear())

    # --- Polling ---

    def _run(self) -> None:
        while not self._stop.is_set():
            message = self._consumer.poll(0.2)
            if message is None:
                continue
            error = message.error()
            if error is None:
                self.messages[message.partition()] += 1
            elif error.code() != KafkaError._PARTITION_EOF:
                self._emit(f"{self.name}: consumer error: {error}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Consumer-group rebalancing demo.")
    parser.add_argument("--name", default=f"consumer-{int(time.time()) % 1000}", help="label shown in the output")
    parser.add_argument("--topic", default=DEFAULT_TOPIC)
    parser.add_argument("--group", help="group id (default: the demo group from the config)")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    args = parser.parse_args(argv)

    sys.stdout.reconfigure(encoding="utf-8")
    settings = load_kafka_config(args.config)
    member = GroupMember(settings, args.name, args.topic, args.group, emit=lambda line: print(line, flush=True))
    print(f"{args.name}: joining group {args.group or settings.consumer_groups.demo!r} on {args.topic!r}. Ctrl+C to leave.", flush=True)
    member.start()
    try:
        while True:
            time.sleep(5)
            if member.messages:
                print(f"{args.name}: messages read per partition {dict(sorted(member.messages.items()))}", flush=True)
    except KeyboardInterrupt:
        print(f"{args.name}: leaving the group...", flush=True)
    finally:
        member.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
