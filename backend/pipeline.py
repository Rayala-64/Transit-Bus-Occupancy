"""Kafka topics, partitions and offsets for the Pipeline monitor page (GET /api/pipeline/topics).

Read-only: it asks the broker for each partition's first and newest offset and reads how far Spark has got from its
checkpoint folder (see backend/metrics.py). Nothing is written. Throughput is NOT computed here: the page polls this
endpoint and divides the change in the newest offset by the elapsed time, so the server keeps no history.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from backend.metrics import MetricsSources, latest_committed_offsets

logger = logging.getLogger(__name__)

# {topic: {partition: (first offset still stored, newest offset = the next message's number)}}
Watermarks = dict[str, dict[int, tuple[int, int]]]


def build_topics(watermarks: Watermarks, committed: dict[str, dict[int, int]] | None) -> list[dict]:
    """One entry per topic with one row per partition. Pure function (no Kafka, no files), so it is easy to test.

    messages = newest - first offset (what is still stored). Spark's offset and the lag are filled in only for topics
    Spark reads (the two input topics); the others report None.
    """
    topics = []
    for name in sorted(watermarks):
        tracked = committed is not None and name in committed
        rows = []
        for partition in sorted(watermarks[name]):
            start, end = watermarks[name][partition]
            spark_offset = committed[name].get(partition) if tracked else None
            rows.append({
                "partition": partition,
                "start_offset": start,
                "end_offset": end,
                "messages": max(end - start, 0),
                "spark_offset": spark_offset,
                "lag": None if spark_offset is None else max(end - spark_offset, 0),
            })
        lags = [r["lag"] for r in rows if r["lag"] is not None]
        topics.append({
            "name": name,
            "tracked_by_spark": tracked,
            "partitions": rows,
            "total_messages": sum(r["messages"] for r in rows),
            "total_end_offset": sum(r["end_offset"] for r in rows),
            "total_lag": sum(lags) if tracked else None,
        })
    return topics


def read_watermarks(sources: MetricsSources) -> Watermarks:
    """Ask the broker for every non-internal topic's partitions. Raises if the broker cannot be reached."""
    from confluent_kafka import Consumer, TopicPartition

    consumer = Consumer({"bootstrap.servers": sources.bootstrap_servers, "group.id": "fastapi-pipeline-probe",
                         "enable.auto.commit": False, "socket.timeout.ms": int(sources.kafka_timeout_sec * 1000)})
    try:
        listing = consumer.list_topics(timeout=sources.kafka_timeout_sec)
        result: Watermarks = {}
        for name, meta in listing.topics.items():
            if name.startswith("_") or meta.error is not None:
                continue  # Kafka's own bookkeeping topics (__consumer_offsets ...)
            result[name] = {}
            for partition in meta.partitions:
                low, high = consumer.get_watermark_offsets(TopicPartition(name, partition), timeout=sources.kafka_timeout_sec)
                result[name][partition] = (low, high)
        return result
    finally:
        consumer.close()


def pipeline_topics(sources: MetricsSources) -> dict:
    """{"status": ok | unavailable, "spark_batch": n or None, "topics": [...], "server_time": ISO text}"""
    found = latest_committed_offsets(sources.checkpoint_dir / "events")
    batch, committed = found if found else (None, None)
    now = datetime.now(timezone.utc).isoformat()
    try:
        watermarks = read_watermarks(sources)
    except Exception as error:  # broker down, library missing ...
        logger.info("pipeline topics unavailable: %s", error)
        return {"status": "unavailable", "spark_batch": batch, "topics": [], "server_time": now}
    return {"status": "ok", "spark_batch": batch, "topics": build_topics(watermarks, committed), "server_time": now}
