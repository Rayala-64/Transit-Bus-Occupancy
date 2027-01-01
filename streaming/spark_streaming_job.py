"""The Spark Structured Streaming job (Phase 3 PRD section 2): read, check, quarantine, deduplicate, store,
and now also work out each bus's occupancy state and predict its occupancy after the next stop.
It also raises overcrowding alerts and keeps the 5-minute route summaries.

    Kafka (vehicle-telemetry + passenger-flow)
          |
     check every message with the simulator's own Pydantic models        (streaming/validation.py)
          |-- bad  --> data/quarantine/invalid_events/*.json             (query "quarantine")
          '-- good --> watermark 2 min --> drop repeated event_id         (query "events")
                 '--> foreachBatch:  features + LightGBM                 (streaming/enrichment.py)
                        1. ONE database transaction: raw events, occupancy_state, predictions, alerts, 5-minute summaries
                        2. then Kafka: occupancy-state, predictions (key vehicle_id) and alerts (key route_id)

Guarantees (amendment C7), stated honestly:
  * Spark's checkpoint remembers the Kafka offsets and the deduplication state, so after a crash the job
    resumes where it stopped. foreachBatch is AT-LEAST-ONCE: the last batch can run twice.
  * That is safe because every database write is an idempotent upsert, so a replayed batch changes nothing.
  * The Kafka output is written AFTER the database commit, so a replay can send the same messages again. They
    are identical (event time, not wall clock) and keyed by vehicle_id; occupancy-state is a compacted topic.
  * The feature memory (headway, recent net flow) is not in the checkpoint. On start-up it is rebuilt from the
    last hours of stored passenger events (decision D2).

Run it inside the Spark container (Windows cannot run Spark directly, see Phase 3 PRD D1):
    docker compose run --rm spark python -m streaming.spark_streaming_job
    docker compose run --rm spark python -m streaming.spark_streaming_job --available-now   (process what is there, then stop)
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

import pyspark
from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F

from db.db_writer import connect, upsert_many
from db.gtfs_reference import next_stop_lookup
from db.queries import recent_passenger_visits
from db.windows import refresh_windows, window_bounds
from ml.features import FeatureState, StopVisit
from ml.model import OccupancyModel
from simulator.clock import BENGALURU
from simulator.models.kafka_config import KafkaSettings, load_kafka_config
from simulator.models.pipeline_config import PipelineSettings, database_password, load_pipeline_config
from streaming.enrichment import Enricher, visit_from_event
from streaming.spark_schemas import CHECK_SCHEMA
from streaming.validation import parse_event, rows_from_events, validate_event_json

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_KAFKA_CONFIG = PROJECT_ROOT / "config" / "kafka_config.yaml"
DEFAULT_PIPELINE_CONFIG = PROJECT_ROOT / "config" / "pipeline_config.yaml"
SCALA_VERSION = "2.13"  # PySpark 4.x is built for Scala 2.13
PROGRESS_LOG_SECONDS = 10

logger = logging.getLogger("streaming")


def validate_for_spark(raw: str | None) -> tuple:
    """The validation result as a plain tuple, in the order of CHECK_SCHEMA."""
    result = validate_event_json(raw)
    return (result.valid, result.reason, result.event_type, result.event_id, result.event_time, result.vehicle_id)


def build_session(settings: PipelineSettings) -> SparkSession:
    connector = f"org.apache.spark:spark-sql-kafka-0-10_{SCALA_VERSION}:{pyspark.__version__}"
    spark = (
        SparkSession.builder.master("local[2]")
        .appName(settings.spark.app_name)
        .config("spark.jars.packages", connector)  # downloaded once, then cached in the spark-ivy volume
        .config("spark.sql.session.timeZone", "UTC")
        .config("spark.sql.shuffle.partitions", str(settings.spark.shuffle_partitions))
        .config("spark.ui.enabled", "false")
        .getOrCreate()
    )
    spark.sparkContext.setLogLevel("WARN")
    return spark


def read_checked_messages(spark: SparkSession, bootstrap: str, topics: list[str], settings: PipelineSettings) -> DataFrame:
    """Every Kafka message with its validation result as columns."""
    raw = (
        spark.readStream.format("kafka")
        .option("kafka.bootstrap.servers", bootstrap)
        .option("subscribe", ",".join(topics))
        .option("startingOffsets", settings.spark.starting_offsets)
        .option("maxOffsetsPerTrigger", settings.spark.max_offsets_per_trigger)
        .load()
    )
    check = F.udf(validate_for_spark, CHECK_SCHEMA)
    return (
        raw.select("topic", "partition", "offset", F.col("timestamp").alias("kafka_timestamp"),
                   F.col("value").cast("string").alias("value"))
        .withColumn("check", check(F.col("value")))
        .select("topic", "partition", "offset", "kafka_timestamp", "value", "check.*")
    )


def good_events(checked: DataFrame, settings: PipelineSettings) -> DataFrame:
    """Valid messages, with late events limited by the watermark and repeated event_ids removed.

    The watermark follows the EVENT time (the simulator's clock), never the time Kafka received the message.
    dropDuplicatesWithinWatermark remembers each event_id only while it is inside the watermark window, so
    the memory it needs stays small. Events older than the watermark are dropped.
    """
    return (
        checked.filter(F.col("valid"))
        .withWatermark("event_time", settings.spark.watermark)
        .dropDuplicatesWithinWatermark(["event_id"])
        .select("event_id", "value")
    )


def bad_events(checked: DataFrame) -> DataFrame:
    """Rejected messages, with where they came from and why they were rejected."""
    return checked.filter(~F.col("valid")).select("topic", "partition", "offset", "kafka_timestamp", "reason", "value")


def build_enricher(settings: PipelineSettings, password: str) -> Enricher:
    """Load the model, the next-stop lookup and the feature memory (rebuilt from stored events)."""
    model = OccupancyModel.load(PROJECT_ROOT / settings.prediction.model_path)
    connection = connect(settings.database, password)
    try:
        next_stops = next_stop_lookup(connection)
        if not next_stops:
            raise SystemExit("the GTFS reference tables are empty. Run first: python -m db.gtfs_reference")
        stored = recent_passenger_visits(connection, settings.prediction.state_seed_hours)
    finally:
        connection.close()
    leg_lengths: dict[tuple[str, int], int] = {}
    for route_id, direction_id, sequence in next_stops:  # the longest stop number of a leg is its length
        key = (route_id, direction_id)
        leg_lengths[key] = max(leg_lengths.get(key, 0), sequence)
    state = FeatureState(leg_lengths, service_timezone=BENGALURU)
    enricher = Enricher(state, model, next_stops, settings.crowding)
    seeded = enricher.seed(StopVisit.from_mapping(row) for row in stored)
    logger.info("model %s loaded; feature memory rebuilt from %d stored passenger events", model.version, seeded)
    return enricher


def publish(spark: SparkSession, bootstrap: str, topic: str, messages: list[tuple[str, str]]) -> None:
    """Send (key, JSON) messages to a Kafka topic with Spark's own Kafka writer (idempotent producer, murmur2 keys)."""
    if messages:
        (spark.createDataFrame(messages, ["key", "value"]).write.format("kafka")
         .option("kafka.bootstrap.servers", bootstrap).option("topic", topic).save())


def make_batch_writer(settings: PipelineSettings, enricher: Enricher, bootstrap: str, kafka: KafkaSettings, topic_prefix: str):
    """The foreachBatch function: enrich one micro-batch, store it in ONE transaction, then publish to Kafka."""
    password = database_password()
    state_topic = topic_prefix + kafka.topic("occupancy-state").name
    prediction_topic = topic_prefix + kafka.topic("predictions").name
    alert_topic = topic_prefix + kafka.topic("alerts").name

    def write_batch(batch: DataFrame, batch_id: int) -> None:
        messages = [row["value"] for row in batch.select("value").collect()]  # small batches: plain Python lists
        if not messages:
            return
        events = [parse_event(raw) for raw in messages]
        tables = rows_from_events(events)
        enriched = enricher.process([visit_from_event(e) for e in events if e.event_type == "PASSENGER_FLOW"])
        tables["occupancy_state"] = [s.to_row() for s in enriched.occupancy_states]
        tables["predictions"] = [p.to_row() for p in enriched.predictions]
        tables["alerts"] = [a.to_row() for a in enriched.alerts]
        bounds = window_bounds(e.event_timestamp for e in events)  # the 5-minute windows this batch touched

        connection = connect(settings.database, password)
        try:
            written = upsert_many(
                connection, tables, settings.database.insert_page_size,
                after_write=(lambda cursor: refresh_windows(cursor, *bounds)) if bounds else None,
            )
        finally:
            connection.close()
        # Only after the database commit. A crash between the two is repaired by the replay (idempotent).
        publish(batch.sparkSession, bootstrap, state_topic, [(s.vehicle_id, s.model_dump_json()) for s in enriched.occupancy_states])
        publish(batch.sparkSession, bootstrap, prediction_topic, [(p.vehicle_id, p.model_dump_json()) for p in enriched.predictions])
        publish(batch.sparkSession, bootstrap, alert_topic, [(a.route_id, a.model_dump_json()) for a in enriched.alerts])
        # "received" is what Spark's own deduplication let through; "stored" is rows written per table.
        logger.info("batch %d: received %d messages, stored %s", batch_id, len(messages), written)

    return write_batch


def start_queries(spark: SparkSession, settings: PipelineSettings, bootstrap: str, topics: list[str],
                  checkpoint_dir: Path, quarantine_dir: Path, available_now: bool, batch_writer) -> list:
    checked = read_checked_messages(spark, bootstrap, topics, settings)
    trigger = {"availableNow": True} if available_now else {"processingTime": f"{settings.spark.trigger_seconds} seconds"}

    events = (
        good_events(checked, settings).writeStream.queryName("events")
        .foreachBatch(batch_writer)
        .option("checkpointLocation", str(checkpoint_dir / "events"))
        .trigger(**trigger).start()
    )
    quarantine = (
        bad_events(checked).writeStream.queryName("quarantine").format("json")
        .option("path", str(quarantine_dir))
        .option("checkpointLocation", str(checkpoint_dir / "quarantine"))
        .outputMode("append").trigger(**trigger).start()
    )
    return [events, quarantine]


def log_progress(queries: list) -> None:
    for query in queries:
        progress = query.lastProgress
        if progress:
            dropped = sum(op.get("numRowsDroppedByWatermark", 0) for op in progress.get("stateOperators", []))
            logger.info("query %-10s rows in batch: %-5s dropped as too late: %s", query.name, progress["numInputRows"], dropped)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the Spark streaming job.")
    parser.add_argument("--pipeline-config", type=Path, default=DEFAULT_PIPELINE_CONFIG)
    parser.add_argument("--kafka-config", type=Path, default=DEFAULT_KAFKA_CONFIG)
    parser.add_argument("--topics", help="comma-separated topics to read (default: the telemetry and passenger-flow topics)")
    parser.add_argument("--topic-prefix", default="", help="text put before EVERY topic name, input and output (used by tests)")
    parser.add_argument("--checkpoint-dir", type=Path, help="default: spark.checkpoint_dir from the config")
    parser.add_argument("--quarantine-dir", type=Path, help="default: spark.quarantine_dir from the config")
    parser.add_argument("--available-now", action="store_true", help="process everything now in the topics, then stop")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(asctime)s %(levelname)s %(message)s")

    settings = load_pipeline_config(args.pipeline_config)
    kafka = load_kafka_config(args.kafka_config)
    topics = args.topics.split(",") if args.topics else [
        args.topic_prefix + kafka.topic_for_event("VEHICLE_TELEMETRY").name,
        args.topic_prefix + kafka.topic_for_event("PASSENGER_FLOW").name]
    checkpoint_dir = args.checkpoint_dir or Path(settings.spark.checkpoint_dir)
    quarantine_dir = args.quarantine_dir or Path(settings.spark.quarantine_dir)

    enricher = build_enricher(settings, database_password())
    spark = build_session(settings)
    logger.info("reading %s from %s; checkpoints in %s; bad messages go to %s",
                topics, kafka.bootstrap_servers, checkpoint_dir, quarantine_dir)
    batch_writer = make_batch_writer(settings, enricher, kafka.bootstrap_servers, kafka, args.topic_prefix)
    queries = start_queries(spark, settings, kafka.bootstrap_servers, topics, checkpoint_dir, quarantine_dir, args.available_now, batch_writer)
    try:
        if args.available_now:
            for query in queries:
                query.awaitTermination()
        else:
            while spark.streams.awaitAnyTermination(PROGRESS_LOG_SECONDS) is not True:
                log_progress(queries)
    except KeyboardInterrupt:
        logger.info("stopped by keyboard")
    finally:
        log_progress(queries)
        for query in queries:
            if query.isActive:
                query.stop()
        spark.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
