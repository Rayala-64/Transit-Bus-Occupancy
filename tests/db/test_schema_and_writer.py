"""TC-D01 to TC-D05: the schema and the idempotent writer, against the real TimescaleDB."""

from __future__ import annotations

import psycopg2
import pytest

from db.apply_schema import apply_schema, hypertables
from db.db_writer import upsert, upsert_many
from tests.db.conftest import alert_row, count, passenger_row, state_row

from pathlib import Path

TIME_SERIES = ["alerts", "occupancy_state", "passenger_flow", "predictions", "vehicle_telemetry", "window_aggregate"]


def test_tc_d01_schema_applies_twice_and_makes_six_hypertables(db):
    apply_schema(db, Path("db/init_schema.sql"))  # a second time: must not fail
    assert hypertables(db) == TIME_SERIES


def test_tc_d02_writing_the_same_batch_twice_adds_no_rows(db):
    rows = [passenger_row(n) for n in range(5)]
    assert upsert(db, "passenger_flow", rows) == 5
    assert upsert(db, "passenger_flow", rows) == 5  # a replayed Spark batch
    assert count(db, "passenger_flow") == 5


def test_tc_d02_a_replayed_row_overwrites_instead_of_duplicating(db):
    upsert(db, "passenger_flow", [passenger_row(1, occupancy=10)])
    upsert(db, "passenger_flow", [passenger_row(1, occupancy=14)])
    with db.cursor() as cursor:
        cursor.execute("SELECT COUNT(*), MAX(current_occupancy) FROM passenger_flow")
        assert cursor.fetchone() == (1, 14)


def test_tc_d02_duplicates_inside_one_batch_collapse_to_one_row(db):
    # The simulator really sends duplicate events; without in-batch removal PostgreSQL would raise
    # "ON CONFLICT DO UPDATE command cannot affect row a second time".
    rows = [passenger_row(1), passenger_row(1), passenger_row(2)]
    assert upsert(db, "passenger_flow", rows) == 2
    assert count(db, "passenger_flow") == 2


def test_tc_d02_alert_replay_is_idempotent(db):
    upsert(db, "alerts", [alert_row(1), alert_row(2)])
    upsert(db, "alerts", [alert_row(1), alert_row(2)])
    assert count(db, "alerts") == 2


def test_tc_d03_a_batch_is_all_or_nothing(db):
    good = passenger_row(1)
    bad = state_row(1, level="CRITICAL")  # the removed fourth level: the CHECK rejects it
    with pytest.raises(psycopg2.errors.CheckViolation):
        upsert_many(db, {"passenger_flow": [good], "occupancy_state": [bad]})
    assert count(db, "passenger_flow") == 0 and count(db, "occupancy_state") == 0


def test_tc_d03_the_connection_is_usable_after_a_failed_batch(db):
    with pytest.raises(psycopg2.errors.CheckViolation):
        upsert(db, "occupancy_state", [state_row(1, level="CRITICAL")])
    assert upsert(db, "occupancy_state", [state_row(1)]) == 1


def test_tc_d04_nullable_columns_accept_none(db):
    upsert(db, "occupancy_state", [state_row(1)])  # headway_sec and delay_sec are None
    with db.cursor() as cursor:
        cursor.execute("SELECT headway_sec, delay_sec FROM occupancy_state")
        assert cursor.fetchone() == (None, None)


def test_tc_d05_one_transaction_writes_several_tables(db):
    written = upsert_many(db, {"passenger_flow": [passenger_row(1)], "occupancy_state": [state_row(1)], "alerts": []})
    assert written == {"passenger_flow": 1, "occupancy_state": 1, "alerts": 0}
    assert count(db, "passenger_flow") == 1 and count(db, "occupancy_state") == 1
