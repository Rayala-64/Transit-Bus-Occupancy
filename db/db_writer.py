"""Writes rows to TimescaleDB so that writing the same rows twice changes nothing.

Why it matters: a Spark micro-batch can be replayed after a crash (Phase 3 PRD C7). Every table
therefore has a UNIQUE key, and each row is written with
    INSERT ... ON CONFLICT (key) DO UPDATE SET <other columns> = EXCLUDED.<other columns>
so a replay overwrites a row with identical values instead of adding a second one.

All tables of one batch are written in ONE transaction: either everything is stored or nothing is.

Table and column names come only from the TABLES registry below, never from the caller's data.
tests/unit/test_db_writer.py checks that the registry matches db/init_schema.sql.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import psycopg2
from psycopg2 import sql
from psycopg2.extensions import connection as Connection
from psycopg2.extras import execute_values

from simulator.models.pipeline_config import DatabaseSettings, database_password

logger = logging.getLogger(__name__)

Row = Mapping[str, Any]


@dataclass(frozen=True)
class TableSpec:
    name: str
    columns: tuple[str, ...]
    key: tuple[str, ...]  # the UNIQUE columns used by ON CONFLICT

    @property
    def update_columns(self) -> tuple[str, ...]:
        return tuple(column for column in self.columns if column not in self.key)


TABLES: dict[str, TableSpec] = {
    spec.name: spec
    for spec in (
        # --- reference tables (GTFS), loaded by db/gtfs_reference.py ---
        TableSpec("gtfs_routes", ("route_id", "route_short_name", "route_long_name"), ("route_id",)),
        TableSpec("gtfs_stops", ("stop_id", "stop_name", "stop_lat", "stop_lon"), ("stop_id",)),
        TableSpec(
            "gtfs_route_stops", ("route_id", "direction_id", "stop_sequence", "stop_id", "cum_dist_m"),
            ("route_id", "direction_id", "stop_sequence"),
        ),
        TableSpec("gtfs_shapes", ("shape_id", "shape_pt_seq", "lat", "lon", "cum_dist_m"), ("shape_id", "shape_pt_seq")),
        TableSpec("gtfs_route_shapes", ("route_id", "direction_id", "shape_id", "headsign"), ("route_id", "direction_id")),
        # --- time-series tables (hypertables) ---
        TableSpec(
            "vehicle_telemetry",
            (
                "event_timestamp", "event_id", "vehicle_id", "vehicle_name", "route_id", "trip_id", "direction_id",
                "stop_sequence", "latitude", "longitude", "speed_kmph", "current_stop_id", "next_stop_id",
                "delay_sec", "vehicle_status", "ingested_at",
            ),
            ("vehicle_id", "event_timestamp"),
        ),
        TableSpec(
            "passenger_flow",
            (
                "event_timestamp", "event_id", "vehicle_id", "route_id", "trip_id", "direction_id", "stop_id",
                "stop_sequence", "boarding_count", "alighting_count", "previous_occupancy", "current_occupancy",
                "total_capacity", "ingested_at",
            ),
            ("vehicle_id", "event_timestamp"),
        ),
        TableSpec(
            "occupancy_state",
            (
                "event_timestamp", "vehicle_id", "route_id", "direction_id", "stop_id", "stop_sequence",
                "current_occupancy", "occupancy_pct", "crowding_level", "headway_sec", "delay_sec",
            ),
            ("vehicle_id", "event_timestamp"),
        ),
        TableSpec(
            "window_aggregate",
            (
                "window_start", "window_end", "route_id", "avg_occupancy_pct", "total_boardings",
                "total_alightings", "max_delay_sec",
            ),
            ("route_id", "window_start", "window_end"),
        ),
        TableSpec(
            "predictions",
            (
                "prediction_time", "vehicle_id", "route_id", "direction_id", "current_stop_id",
                "predicted_next_stop_id", "predicted_occupancy_pct", "predicted_crowding_level", "model_version",
            ),
            ("vehicle_id", "prediction_time"),
        ),
        TableSpec(
            "alerts",
            (
                "created_at", "alert_id", "route_id", "vehicle_id", "stop_id", "alert_type", "severity",
                "occupancy_pct", "predicted_occupancy_pct", "message",
            ),
            ("alert_id", "created_at"),
        ),
    )
}


def prepare_rows(spec: TableSpec, rows: Iterable[Row]) -> list[tuple[Any, ...]]:
    """Check every row has exactly the table's columns, drop repeats of the same key (the last one wins),
    and return the values in column order.

    Repeats must be removed first: PostgreSQL refuses an ON CONFLICT DO UPDATE statement that would
    change the same row twice ("cannot affect row a second time"), and the simulator does send duplicates.
    """
    expected = set(spec.columns)
    by_key: dict[tuple[Any, ...], tuple[Any, ...]] = {}
    for position, row in enumerate(rows):
        given = set(row)
        if given != expected:
            missing, extra = sorted(expected - given), sorted(given - expected)
            raise ValueError(f"{spec.name} row {position}: missing columns {missing}, unexpected columns {extra}")
        by_key[tuple(row[column] for column in spec.key)] = tuple(row[column] for column in spec.columns)
    return list(by_key.values())


def upsert_statement(spec: TableSpec) -> sql.Composed:
    """INSERT ... VALUES %s ON CONFLICT (key) DO UPDATE SET ..., built from the registry only."""
    return sql.SQL("INSERT INTO {table} ({columns}) VALUES %s ON CONFLICT ({key}) DO UPDATE SET {updates}").format(
        table=sql.Identifier(spec.name),
        columns=sql.SQL(", ").join(sql.Identifier(c) for c in spec.columns),
        key=sql.SQL(", ").join(sql.Identifier(c) for c in spec.key),
        updates=sql.SQL(", ").join(
            sql.SQL("{c} = EXCLUDED.{c}").format(c=sql.Identifier(c)) for c in spec.update_columns
        ),
    )


def upsert_many(
    conn: Connection, batches: Mapping[str, Sequence[Row]], page_size: int = 1000,
    after_write: Callable[[Any], None] | None = None,
) -> dict[str, int]:
    """Write rows for several tables in one transaction. Returns rows written per table.

    Calling it again with the same rows leaves the tables unchanged. If anything fails, nothing is stored.
    `after_write(cursor)`, if given, runs in the SAME transaction after the rows are written (used to refresh the
    window summaries), so the rows and anything derived from them are stored together or not at all.
    """
    unknown = sorted(set(batches) - set(TABLES))
    if unknown:
        raise ValueError(f"unknown table(s): {unknown}")
    prepared = {name: prepare_rows(TABLES[name], rows) for name, rows in batches.items()}  # validate before writing
    written: dict[str, int] = {}
    with conn:  # commit on success, roll back on any error
        with conn.cursor() as cursor:
            for name, values in prepared.items():
                if values:
                    execute_values(cursor, upsert_statement(TABLES[name]), values, page_size=page_size)
                written[name] = len(values)
            if after_write is not None:
                after_write(cursor)
    logger.debug("upserted %s", written)
    return written


def upsert(conn: Connection, table: str, rows: Sequence[Row], page_size: int = 1000) -> int:
    """Write rows for one table. See upsert_many."""
    return upsert_many(conn, {table: rows}, page_size)[table]


def connect(settings: DatabaseSettings, password: str | None = None) -> Connection:
    """Open a connection. The password comes from POSTGRES_PASSWORD or .env unless given."""
    return psycopg2.connect(**settings.connection_kwargs(password if password is not None else database_password()))
