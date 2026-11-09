"""Spark column layouts used by the streaming job.

The event fields themselves are NOT repeated here: the validation step parses each message with the
simulator's Pydantic models (single source of truth), and only the small result of that check becomes
Spark columns.
"""

from __future__ import annotations

from pyspark.sql.types import BooleanType, StringType, StructField, StructType, TimestampType

# What the validation UDF returns for every message (same order as the tuple in the job).
CHECK_SCHEMA = StructType([
    StructField("valid", BooleanType(), False),
    StructField("reason", StringType(), True),  # why a message was rejected
    StructField("event_type", StringType(), True),
    StructField("event_id", StringType(), True),
    StructField("event_time", TimestampType(), True),  # the event's own time: drives the watermark
    StructField("vehicle_id", StringType(), True),
])
