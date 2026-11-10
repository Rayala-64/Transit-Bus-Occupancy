"""TC-D09 to TC-D12: the 5-minute route summaries, recomputed from the raw tables, against the real TimescaleDB."""

from __future__ import annotations

from datetime import timedelta

import pytest

from db.db_writer import upsert, upsert_many
from db.windows import refresh_windows, window_bounds
from tests.db.conftest import T0, count, passenger_row


def telemetry_row(number: int, delay: int, route: str = "1097", vehicle: str = "BMTC_R1_01") -> dict:
    return {
        "event_timestamp": T0 + timedelta(seconds=5 * number), "event_id": f"evt_tel_{number:016x}", "vehicle_id": vehicle,
        "vehicle_name": "KA-01-F-4500", "route_id": route, "trip_id": "4759", "direction_id": 0, "stop_sequence": 3,
        "latitude": 12.97, "longitude": 77.64, "speed_kmph": 20.0, "current_stop_id": "S3", "next_stop_id": "S4",
        "delay_sec": delay, "vehicle_status": "IN_TRANSIT", "ingested_at": T0,
    }


def refresh(conn, rows) -> None:
    low, high = window_bounds(r["event_timestamp"] for r in rows)
    with conn, conn.cursor() as cursor:
        refresh_windows(cursor, low, high)


def windows(conn) -> list[tuple]:
    with conn.cursor() as cursor:
        cursor.execute("SELECT route_id, window_start, window_end, avg_occupancy_pct, total_boardings, total_alightings, max_delay_sec "
                       "FROM window_aggregate ORDER BY route_id, window_start")
        return cursor.fetchall()


def test_tc_d09_events_are_grouped_into_five_minute_windows(db):
    # passenger_row(n): one stop every 2 minutes; n = 0, 1, 2 are in 08:00-08:05 and n = 3, 4 in 08:05-08:10.
    rows = [passenger_row(n, occupancy=10 * (n + 1)) for n in range(5)]  # 10, 20, 30, 40, 50 passengers
    upsert(db, "passenger_flow", rows)
    refresh(db, rows)
    first, second = windows(db)
    assert first[1] == T0 and first[2] == T0 + timedelta(minutes=5)
    assert first[3] == pytest.approx(100 * (10 + 20 + 30) / 3 / 60) and (first[4], first[5]) == (9, 3)  # 3 stops: boarded 3, alighted 1 each
    assert second[1] == T0 + timedelta(minutes=5)
    assert second[3] == pytest.approx(100 * (40 + 50) / 2 / 60) and (second[4], second[5]) == (6, 2)


def test_tc_d10_recomputing_twice_changes_nothing(db):
    rows = [passenger_row(n) for n in range(5)]
    upsert(db, "passenger_flow", rows)
    refresh(db, rows)
    once = windows(db)
    refresh(db, rows)
    assert windows(db) == once and count(db, "window_aggregate") == 2


def test_tc_d10_a_late_event_updates_its_old_window(db):
    rows = [passenger_row(n, occupancy=30) for n in (0, 1, 3)]
    upsert(db, "passenger_flow", rows)
    refresh(db, rows)
    before = windows(db)[0]
    late = [passenger_row(2, vehicle="BMTC_R1_02", occupancy=60)]  # arrives after the later window was already built
    upsert(db, "passenger_flow", late)
    refresh(db, late)
    after = windows(db)[0]
    assert before[4] == 6 and after[4] == 9  # boardings 2 stops -> 3 stops
    assert after[3] == pytest.approx(100 * (30 + 30 + 60) / 3 / 60)
    assert count(db, "window_aggregate") == 2


def test_tc_d11_the_largest_delay_of_the_route_in_the_window_is_reported(db):
    pax = [passenger_row(0), passenger_row(1)]
    tel = [telemetry_row(1, 30), telemetry_row(2, 240), telemetry_row(3, -20)]
    upsert_many(db, {"passenger_flow": pax, "vehicle_telemetry": tel})
    refresh(db, pax + tel)
    assert windows(db)[0][6] == 240


def test_tc_d11_a_window_without_telemetry_has_no_delay(db):
    rows = [passenger_row(0)]
    upsert(db, "passenger_flow", rows)
    refresh(db, rows)
    assert windows(db)[0][6] is None


def test_tc_d11_routes_are_summarised_separately(db):
    a, b = passenger_row(0, occupancy=12), {**passenger_row(0, vehicle="BMTC_R2_01", occupancy=48), "route_id": "1066"}
    upsert(db, "passenger_flow", [a, b])
    refresh(db, [a, b])
    by_route = {w[0]: w[3] for w in windows(db)}
    assert by_route["1097"] == pytest.approx(20.0) and by_route["1066"] == pytest.approx(80.0)


def test_tc_d12_only_the_asked_windows_are_recomputed(db):
    rows = [passenger_row(0), passenger_row(3)]  # two different windows
    upsert(db, "passenger_flow", rows)
    refresh(db, rows[:1])  # only the first window
    assert [w[1] for w in windows(db)] == [T0]


def test_tc_d12_rows_and_summaries_are_stored_together_or_not_at_all(db):
    def failing(cursor):
        raise RuntimeError("the summary step failed")

    with pytest.raises(RuntimeError):
        upsert_many(db, {"passenger_flow": [passenger_row(0)]}, after_write=failing)
    assert count(db, "passenger_flow") == 0 and count(db, "window_aggregate") == 0


def test_tc_d12_the_summary_step_runs_in_the_same_transaction_as_the_write(db):
    rows = [passenger_row(0), passenger_row(1)]
    low, high = window_bounds(r["event_timestamp"] for r in rows)
    upsert_many(db, {"passenger_flow": rows}, after_write=lambda cursor: refresh_windows(cursor, low, high))
    assert count(db, "passenger_flow") == 2 and count(db, "window_aggregate") == 1
