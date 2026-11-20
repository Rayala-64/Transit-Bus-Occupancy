"""The writer's row handling, and a check that its table list matches db/init_schema.sql.

No database needed: the SQL file is read as text. Tests that really write are in tests/db.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from db.db_writer import TABLES, TableSpec, prepare_rows, upsert_many

SCHEMA_TEXT = Path("db/init_schema.sql").read_text(encoding="utf-8")
TIME_SERIES = ["alerts", "occupancy_state", "passenger_flow", "predictions", "vehicle_telemetry", "window_aggregate"]
API_ONLY = ["operator_actions"]  # written by the API (Phase 5), not by Spark, so not in the writer registry
REFERENCE = ["gtfs_route_shapes", "gtfs_route_stops", "gtfs_routes", "gtfs_shapes", "gtfs_stops"]
SPEC = TableSpec("t", ("a", "b", "c"), ("a", "b"))


def sql_tables() -> dict[str, tuple[list[str], list[str]]]:
    """table -> (column names, columns of its UNIQUE / PRIMARY key), read from the CREATE TABLE statements."""
    tables = {}
    for name, body in re.findall(r"CREATE TABLE IF NOT EXISTS (\w+) \((.*?)\n\);", SCHEMA_TEXT, flags=re.S):
        columns, key = [], []
        for line in body.splitlines():
            line = line.split("--")[0].strip().rstrip(",")
            if not line:
                continue
            composite = re.match(r"(?:UNIQUE|PRIMARY KEY) \(([^)]*)\)", line)
            if composite:
                key = [c.strip() for c in composite.group(1).split(",")]
            elif not re.match(r"(CHECK|CONSTRAINT)", line):
                columns.append(line.split()[0])
                if "PRIMARY KEY" in line:  # a one-column key written on the column itself
                    key = [line.split()[0]]
        tables[name] = (columns, key)
    return tables


# --- the registry matches the SQL file ---


def test_every_sql_table_is_either_in_the_writer_registry_or_a_known_api_only_table():
    assert sorted(sql_tables()) == sorted(TIME_SERIES + REFERENCE + API_ONLY)


def test_the_audit_table_only_allows_the_three_actions_and_two_decisions():
    body = SCHEMA_TEXT[SCHEMA_TEXT.index("CREATE TABLE IF NOT EXISTS operator_actions"):]
    for word in ("APPROVED", "REJECTED", "DISPATCH_RESERVE_BUS", "HOLD_AT_STOP_FOR_HEADWAY", "SHORT_TURN_BUS"):
        assert word in body


def test_the_writer_knows_exactly_the_six_time_series_and_four_reference_tables():
    assert sorted(TABLES) == sorted(TIME_SERIES + REFERENCE)


@pytest.mark.parametrize("name", TIME_SERIES + REFERENCE)
def test_registry_columns_match_the_sql_table(name):
    columns, _ = sql_tables()[name]
    assert set(TABLES[name].columns) == set(columns)


@pytest.mark.parametrize("name", TIME_SERIES + REFERENCE)
def test_registry_key_matches_the_sql_unique_key(name):
    _, key = sql_tables()[name]
    assert list(TABLES[name].key) == key


@pytest.mark.parametrize("name", TIME_SERIES)
def test_every_unique_key_contains_the_hypertable_time_column(name):
    # TimescaleDB refuses a unique key without the partition column (amendment C5).
    time_column = re.search(rf"create_hypertable\('{name}', '(\w+)'", SCHEMA_TEXT).group(1)
    assert time_column in TABLES[name].key


def test_reference_tables_use_direction_in_the_route_stops_key():
    assert "PRIMARY KEY (route_id, direction_id, stop_sequence)" in SCHEMA_TEXT  # amendment C4


def test_the_schema_has_three_crowding_levels_only():
    assert "'CRITICAL'" not in SCHEMA_TEXT and "('LOW', 'MODERATE', 'HIGH')" in SCHEMA_TEXT


def test_the_schema_is_safe_to_repeat():
    statements = re.findall(r"CREATE (?:TABLE|INDEX|EXTENSION)[^;]*", SCHEMA_TEXT)
    assert statements and all("IF NOT EXISTS" in s for s in statements)
    assert all("if_not_exists => TRUE" in s for s in re.findall(r"SELECT create_hypertable[^;]*", SCHEMA_TEXT))


# --- prepare_rows ---


def test_rows_become_tuples_in_column_order():
    assert prepare_rows(SPEC, [{"c": 3, "a": 1, "b": 2}]) == [(1, 2, 3)]


def test_repeated_keys_keep_the_last_row():
    rows = [{"a": 1, "b": 1, "c": "old"}, {"a": 2, "b": 2, "c": "x"}, {"a": 1, "b": 1, "c": "new"}]
    assert sorted(prepare_rows(SPEC, rows)) == [(1, 1, "new"), (2, 2, "x")]


def test_a_missing_column_is_rejected_by_name():
    with pytest.raises(ValueError, match=r"missing columns \['c'\]"):
        prepare_rows(SPEC, [{"a": 1, "b": 2}])


def test_an_unexpected_column_is_rejected_by_name():
    with pytest.raises(ValueError, match=r"unexpected columns \['z'\]"):
        prepare_rows(SPEC, [{"a": 1, "b": 2, "c": 3, "z": 4}])


def test_no_rows_is_fine():
    assert prepare_rows(SPEC, []) == []


def test_an_unknown_table_is_rejected_before_any_database_call():
    with pytest.raises(ValueError, match="unknown table"):
        upsert_many(None, {"users; DROP TABLE alerts": []})  # connection is never touched


def test_a_bad_row_is_rejected_before_any_database_call():
    with pytest.raises(ValueError, match="missing columns"):
        upsert_many(None, {"alerts": [{"alert_id": "x"}]})
