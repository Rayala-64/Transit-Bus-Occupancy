"""Checks that Spark can read our Kafka topic (Phase 2 PRD TC-K05). Optional, not part of the pipeline.

It reads a few messages from a topic in batch mode and prints PASS or FAIL. It proves the
pieces Phase 3 needs: Java, PySpark, the Spark-Kafka connector, and our message format.

Needs:  pip install -r requirements-spark.txt   (and a running broker with some messages:
        docker compose up -d, then  python -m simulator.controller --publish --hours 0.1 --no-wait)

Usage:  python -m tools.spark_readiness_check [--topic vehicle-telemetry] [--count 10]
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path

from simulator.models.kafka_config import load_kafka_config

DEFAULT_CONFIG = Path(__file__).resolve().parent.parent / "config" / "kafka_config.yaml"
SCALA_VERSION = "2.13"  # PySpark 4.x is built for Scala 2.13


def fail(reason: str) -> int:
    print(f"FAIL: {reason}")
    return 1


def check_messages(rows: list[tuple[str, str]], expected: int) -> str | None:
    """Return a reason if the messages are not what Phase 3 expects, else None."""
    if len(rows) < expected:
        return (
            f"only {len(rows)} messages found, wanted {expected}. "
            "Publish some first: python -m simulator.controller --publish --hours 0.1 --no-wait"
        )
    for key, value in rows[:expected]:
        try:
            event = json.loads(value)
        except json.JSONDecodeError:
            return f"a message value is not valid JSON: {value[:80]!r}"
        if event.get("vehicle_id") != key:
            return f"message key {key!r} does not match vehicle_id {event.get('vehicle_id')!r}"
        if not event.get("event_id") or not event.get("event_timestamp"):
            return "a message is missing event_id or event_timestamp"
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read messages from Kafka with Spark.")
    parser.add_argument("--topic", default="vehicle-telemetry")
    parser.add_argument("--count", type=int, default=10)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")

    if shutil.which("java") is None and not os.environ.get("JAVA_HOME"):
        return fail("Java was not found. PySpark 4 needs Java 17 or newer.")
    try:
        import pyspark
        from pyspark.sql import SparkSession
    except ImportError:
        return fail("PySpark is not installed. Run: pip install -r requirements-spark.txt")

    bootstrap = load_kafka_config(args.config).bootstrap_servers
    connector = f"org.apache.spark:spark-sql-kafka-0-10_{SCALA_VERSION}:{pyspark.__version__}"
    print(f"PySpark {pyspark.__version__}; connector {connector}; broker {bootstrap}; topic {args.topic}")
    print("Starting Spark (the first run downloads the connector from Maven, which can take a minute)...")

    spark = (
        SparkSession.builder.master("local[1]")
        .appName("kafka-readiness-check")
        .config("spark.jars.packages", connector)
        .config("spark.ui.enabled", "false")
        .config("spark.sql.shuffle.partitions", "1")
        .getOrCreate()
    )
    spark.sparkContext.setLogLevel("ERROR")
    try:
        frame = (
            spark.read.format("kafka")
            .option("kafka.bootstrap.servers", bootstrap)
            .option("subscribe", args.topic)
            .option("startingOffsets", "earliest")
            .option("endingOffsets", "latest")
            .load()
            .selectExpr("CAST(key AS STRING) AS key", "CAST(value AS STRING) AS value")
            .limit(args.count)
        )
        rows = [(row["key"], row["value"]) for row in frame.collect()]
    except Exception as error:  # Spark errors are long; show the first line, which names the cause
        return fail(f"Spark could not read from Kafka: {str(error).splitlines()[0]}")
    finally:
        spark.stop()

    problem = check_messages(rows, args.count)
    if problem:
        return fail(problem)
    print(f"PASS: read {len(rows)} messages from {args.topic!r}; first key {rows[0][0]!r}, all values valid JSON.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
