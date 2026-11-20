"""Builders for the rows the API tests put into the scratch database (real stop ids, so the name joins are exercised)."""

from __future__ import annotations

from datetime import datetime, timedelta

from db.db_writer import upsert
from tests.db.conftest import T0

ROUTE, DIRECTION = "1097", 0  # V-335E towards Kadugodi: 46 stops


def leg_stop_ids(conn, route: str = ROUTE, direction: int = DIRECTION) -> list[str]:
    with conn.cursor() as cursor:
        cursor.execute("SELECT stop_id FROM gtfs_route_stops WHERE route_id=%s AND direction_id=%s ORDER BY stop_sequence", (route, direction))
        return [row[0] for row in cursor.fetchall()]


def at(seconds: int) -> datetime:
    return T0 + timedelta(seconds=seconds)


def telemetry(stops: list[str], vehicle: str, seq: int, seconds: int, *, route: str = ROUTE, direction: int = DIRECTION,
              status: str = "IN_TRANSIT", delay: int = 30, number: int = 0) -> dict:
    """The telemetry row of `vehicle` at `seconds` after T0, last at (or just left) stop number `seq`."""
    return {
        "event_timestamp": at(seconds), "event_id": f"evt_tel_{vehicle[-2:]}{seconds:010d}{number:04d}", "vehicle_id": vehicle,
        "vehicle_name": None, "route_id": route, "trip_id": "4759", "direction_id": direction, "stop_sequence": seq,
        "latitude": 12.97 + seq / 1000, "longitude": 77.59 + seq / 1000, "speed_kmph": 21.5,
        "current_stop_id": stops[seq - 1], "next_stop_id": stops[seq] if seq < len(stops) else None,
        "delay_sec": delay, "vehicle_status": status, "ingested_at": at(seconds)}


def passenger(stops: list[str], vehicle: str, seq: int, seconds: int, occupancy: int, *, route: str = ROUTE, direction: int = DIRECTION) -> dict:
    return {
        "event_timestamp": at(seconds), "event_id": f"evt_pax_{vehicle[-2:]}{seconds:010d}", "vehicle_id": vehicle,
        "route_id": route, "trip_id": "4759", "direction_id": direction, "stop_id": stops[seq - 1], "stop_sequence": seq,
        "boarding_count": 2, "alighting_count": 1, "previous_occupancy": max(occupancy - 1, 0), "current_occupancy": occupancy,
        "total_capacity": 60, "ingested_at": at(seconds)}


def level(pct: float) -> str:
    return "HIGH" if pct >= 85 else "MODERATE" if pct >= 50 else "LOW"


def state(stops: list[str], vehicle: str, seq: int, seconds: int, occupancy: int, *, route: str = ROUTE, direction: int = DIRECTION) -> dict:
    pct = round(occupancy * 100 / 60, 1)
    return {
        "event_timestamp": at(seconds), "vehicle_id": vehicle, "route_id": route, "direction_id": direction, "stop_id": stops[seq - 1],
        "stop_sequence": seq, "current_occupancy": occupancy, "occupancy_pct": pct, "crowding_level": level(pct),
        "headway_sec": None, "delay_sec": None}


def prediction(stops: list[str], vehicle: str, seq: int, seconds: int, pct: float, *, route: str = ROUTE, direction: int = DIRECTION) -> dict:
    """A forecast made when the bus was at stop `seq`, for stop `seq + 1`."""
    return {
        "prediction_time": at(seconds), "vehicle_id": vehicle, "route_id": route, "direction_id": direction,
        "current_stop_id": stops[seq - 1], "predicted_next_stop_id": stops[seq], "predicted_occupancy_pct": pct,
        "predicted_crowding_level": level(pct), "model_version": "lgbm_occupancy_v1"}


def alert(number: int, seconds: int, *, route: str = ROUTE, vehicle: str = "BMTC_R9_01", stop_id: str = "S1") -> dict:
    return {
        "created_at": at(seconds), "alert_id": f"alert_{number:016x}", "route_id": route, "vehicle_id": vehicle, "stop_id": stop_id,
        "alert_type": "OVERCROWDING", "severity": "HIGH", "occupancy_pct": 88.3, "predicted_occupancy_pct": None,
        "message": f"Bus {vehicle} is at 88% capacity"}


def window(route: str, minute: int, avg: float) -> dict:
    return {
        "window_start": at(minute * 60), "window_end": at(minute * 60 + 300), "route_id": route, "avg_occupancy_pct": avg,
        "total_boardings": 10 + minute, "total_alightings": 5 + minute, "max_delay_sec": None}


def put(conn, table: str, rows: list[dict]) -> None:
    upsert(conn, table, rows)
