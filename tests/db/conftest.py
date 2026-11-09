"""Shared set-up for tests that need the real local TimescaleDB.

If the database is not running (or has no password configured) these tests are SKIPPED, not passed:
    copy .env.example .env      (then choose a password)
    docker compose up -d timescaledb

Every test works in its own throw-away schema (test_<id>), so the real tables are never touched.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import psycopg2
import pytest

from db.apply_schema import apply_schema
from db.db_writer import connect
from simulator.models.pipeline_config import MissingPasswordError, load_pipeline_config

T0 = datetime(2026, 11, 9, 8, 0, tzinfo=UTC)


def pytest_collection_modifyitems(items):
    for item in items:
        if "tests/db/" in item.nodeid.replace("\\", "/"):
            item.add_marker(pytest.mark.db)


@pytest.fixture(scope="session")
def db_connection():
    settings = load_pipeline_config("config/pipeline_config.yaml")
    try:
        conn = connect(settings.database)
    except MissingPasswordError as error:
        pytest.skip(str(error))
    except psycopg2.OperationalError as error:
        pytest.skip(f"no TimescaleDB at {settings.database.host}:{settings.database.port} ({str(error).strip()[:80]})")
    conn.autocommit = True
    with conn.cursor() as cursor:
        cursor.execute("CREATE EXTENSION IF NOT EXISTS timescaledb")  # in public, before any scratch schema exists
    conn.autocommit = False
    yield conn
    conn.close()


@pytest.fixture
def db(db_connection) -> Iterator:
    """A connection whose tables live in a fresh schema that is dropped afterwards."""
    schema = f"test_{uuid.uuid4().hex[:8]}"
    db_connection.autocommit = True
    with db_connection.cursor() as cursor:
        cursor.execute(f"CREATE SCHEMA {schema}")
        cursor.execute(f"SET search_path TO {schema}, public")
    db_connection.autocommit = False
    apply_schema(db_connection, Path("db/init_schema.sql"))
    yield db_connection
    db_connection.rollback()
    db_connection.autocommit = True
    with db_connection.cursor() as cursor:
        cursor.execute("SET search_path TO public")
        cursor.execute(f"DROP SCHEMA {schema} CASCADE")
    db_connection.autocommit = False


def count(conn, table: str) -> int:
    with conn.cursor() as cursor:
        cursor.execute(f"SELECT COUNT(*) FROM {table}")
        return cursor.fetchone()[0]


def passenger_row(number: int, vehicle: str = "BMTC_R1_01", occupancy: int = 10) -> dict:
    """A valid passenger_flow row for event `number` of a bus (one stop every 120 simulated seconds)."""
    return {
        "event_timestamp": T0 + timedelta(seconds=120 * number), "event_id": f"evt_pax_{number:016x}",
        "vehicle_id": vehicle, "route_id": "1097", "trip_id": "4759", "direction_id": 0, "stop_id": f"S{number}",
        "stop_sequence": number + 1, "boarding_count": 3, "alighting_count": 1, "previous_occupancy": occupancy - 2,
        "current_occupancy": occupancy, "total_capacity": 60, "ingested_at": T0 + timedelta(seconds=120 * number + 1),
    }


def state_row(number: int, vehicle: str = "BMTC_R1_01", level: str = "LOW") -> dict:
    return {
        "event_timestamp": T0 + timedelta(seconds=120 * number), "vehicle_id": vehicle, "route_id": "1097",
        "direction_id": 0, "stop_id": f"S{number}", "stop_sequence": number + 1, "current_occupancy": 10,
        "occupancy_pct": 16.7, "crowding_level": level, "headway_sec": None, "delay_sec": None,
    }


def alert_row(number: int) -> dict:
    return {
        "created_at": T0 + timedelta(seconds=120 * number), "alert_id": f"alert_{number:04d}", "route_id": "1097",
        "vehicle_id": "BMTC_R1_01", "stop_id": f"S{number}", "alert_type": "OVERCROWDING", "severity": "HIGH",
        "occupancy_pct": 90.0, "predicted_occupancy_pct": None, "message": "Bus is nearly full",
    }
