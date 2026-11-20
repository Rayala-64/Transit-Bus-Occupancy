"""Pipeline health numbers for the status bar and the viva (Phase 4 PRD GET /api/system/metrics).

Kafka lag note (amendment A7): Spark does not use a Kafka consumer group. It records how far it has read in its own
checkpoint folder. So lag per partition = newest offset in the topic - the offset in Spark's last COMPLETED batch
(the newest file in checkpoints/events/commits, and the matching file in checkpoints/events/offsets).
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path

from backend.db import Database

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
TABLES = ("vehicle_telemetry", "passenger_flow", "occupancy_state", "predictions", "alerts", "window_aggregate")


@dataclass(frozen=True)
class MetricsSources:
    """Where the numbers come from. Passed in so tests can point at temporary folders and a dead broker."""

    checkpoint_dir: Path          # Spark's checkpoint root; the main query lives in <root>/events
    quarantine_dir: Path          # Spark writes rejected events here as JSON lines
    bootstrap_servers: str
    kafka_timeout_sec: float = 3.0


def latest_committed_offsets(query_checkpoint: Path) -> tuple[int, dict[str, dict[int, int]]] | None:
    """(batch id, {topic: {partition: next offset to read}}) of Spark's newest completed batch, or None if there is none."""
    commits, offsets = query_checkpoint / "commits", query_checkpoint / "offsets"
    if not commits.is_dir():
        return None
    done = sorted((int(f.name) for f in commits.iterdir() if re.fullmatch(r"\d+", f.name)), reverse=True)
    for batch in done:
        try:
            lines = (offsets / str(batch)).read_text(encoding="utf-8").splitlines()
            # line 1 "v1", line 2 batch metadata, line 3 the source offsets (one JSON object for the Kafka source)
            parsed = json.loads(lines[2])
            return batch, {topic: {int(p): int(o) for p, o in parts.items()} for topic, parts in parsed.items()}
        except (OSError, IndexError, ValueError, AttributeError):
            continue  # a half-written file: fall back to the previous batch
    return None


def compute_lag(end_offsets: dict[tuple[str, int], int], committed: dict[str, dict[int, int]]) -> list[dict]:
    """One row per partition. Pure function: lag = newest offset - Spark's offset, never below zero."""
    rows = []
    for topic, partitions in sorted(committed.items()):
        for partition, offset in sorted(partitions.items()):
            end = end_offsets.get((topic, partition))
            rows.append({"topic": topic, "partition": partition, "end_offset": end, "committed_offset": offset,
                         "lag": None if end is None else max(end - offset, 0)})
    return rows


def kafka_lag(sources: MetricsSources) -> dict:
    """{"status": ok | no_checkpoint | unavailable, "batch": id, "partitions": [...], "total_lag": n}"""
    found = latest_committed_offsets(sources.checkpoint_dir / "events")
    if found is None:
        return {"status": "no_checkpoint", "batch": None, "partitions": [], "total_lag": None}
    batch, committed = found
    try:
        from confluent_kafka import Consumer, KafkaException, TopicPartition

        consumer = Consumer({"bootstrap.servers": sources.bootstrap_servers, "group.id": "fastapi-metrics-probe",
                             "enable.auto.commit": False, "socket.timeout.ms": int(sources.kafka_timeout_sec * 1000)})
        try:
            consumer.list_topics(timeout=sources.kafka_timeout_sec)  # fail fast if the broker is down
            ends = {}
            for topic, partitions in committed.items():
                for partition in partitions:
                    _, high = consumer.get_watermark_offsets(TopicPartition(topic, partition), timeout=sources.kafka_timeout_sec)
                    ends[(topic, partition)] = high
        finally:
            consumer.close()
    except Exception as error:  # broker down, topic deleted, library missing...
        logger.info("kafka lag unavailable: %s", error)
        return {"status": "unavailable", "batch": batch, "partitions": [], "total_lag": None}
    rows = compute_lag(ends, committed)
    return {"status": "ok", "batch": batch, "partitions": rows, "total_lag": sum(r["lag"] or 0 for r in rows)}


def quarantine_count(quarantine_dir: Path) -> int:
    """Rejected events so far: one JSON line per event in the files Spark wrote (its _spark_metadata folder is skipped)."""
    if not quarantine_dir.is_dir():
        return 0
    total = 0
    for file in quarantine_dir.glob("*.json"):
        with file.open("rb") as handle:
            total += sum(1 for line in handle if line.strip())
    return total


def table_counts(db: Database) -> dict[str, int]:
    return {table: db.fetch_one(f"SELECT COUNT(*) AS n FROM {table}")["n"] for table in TABLES}  # table names are constants
