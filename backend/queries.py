"""All SQL the API runs, in one place. Phase 5's agent tools will import these same functions.

Every statement only reads. Queries use stored event times so historical fixtures remain repeatable.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime

from backend.db import Database
from backend.eta import LAYOVER, MAX_AGE, boarding_options
from backend.schemas import (
    AlertOut, BusOut, DirectionOut, LegStopsOut, OccupancyPoint, PredictionPoint, RouteAnalyticsOut,
    RouteOut, StopOut, StopRefOut, TripOut, VehicleDetailOut, WindowPoint,
)

ROUTES_SQL = "SELECT route_id, route_short_name, route_long_name FROM gtfs_routes ORDER BY route_short_name, route_id"
LEGS_SQL = "SELECT route_id, direction_id, shape_id, headsign FROM gtfs_route_shapes ORDER BY route_id, direction_id"
LEG_STOPS_SQL = """
    SELECT rs.route_id, rs.direction_id, rs.stop_sequence, rs.stop_id, rs.cum_dist_m, s.stop_name, s.stop_lat, s.stop_lon
    FROM gtfs_route_stops rs JOIN gtfs_stops s USING (stop_id)
    ORDER BY rs.route_id, rs.direction_id, rs.stop_sequence
"""
SHAPES_SQL = "SELECT shape_id, lat, lon FROM gtfs_shapes ORDER BY shape_id, shape_pt_seq"
LATEST_EVENT_SQL = "SELECT MAX(event_timestamp) AS latest FROM vehicle_telemetry"


def load_route_catalog(db: Database) -> list[RouteOut]:
    """The static network: every route with both directions, stops and polyline. Small (about 1,900 points)."""
    routes = db.fetch_all(ROUTES_SQL)
    legs = db.fetch_all(LEGS_SQL)
    polylines: dict[str, list[tuple[float, float]]] = defaultdict(list)
    for row in db.fetch_all(SHAPES_SQL):
        polylines[row["shape_id"]].append((row["lat"], row["lon"]))
    stops: dict[tuple[str, int], list[StopOut]] = defaultdict(list)
    for row in db.fetch_all(LEG_STOPS_SQL):
        stops[(row["route_id"], row["direction_id"])].append(StopOut(
            sequence=row["stop_sequence"], stop_id=row["stop_id"], name=row["stop_name"],
            lat=row["stop_lat"], lon=row["stop_lon"], cum_dist_m=row["cum_dist_m"]))
    legs_by_route: dict[str, list[DirectionOut]] = defaultdict(list)
    for leg in legs:
        legs_by_route[leg["route_id"]].append(DirectionOut(
            direction_id=leg["direction_id"], headsign=leg["headsign"], shape_id=leg["shape_id"],
            stops=stops[(leg["route_id"], leg["direction_id"])], polyline=polylines[leg["shape_id"]]))
    return [
        RouteOut(route_id=r["route_id"], short_name=r["route_short_name"], long_name=r["route_long_name"],
                 directions=legs_by_route[r["route_id"]])
        for r in routes
    ]


def leg_stop_lists(catalog: list[RouteOut]) -> list[LegStopsOut]:
    """The lightweight stop lists (no coordinates, no polylines) for the From/To picker."""
    return [
        LegStopsOut(
            route_id=route.route_id, route_name=route.short_name, direction_id=d.direction_id, headsign=d.headsign,
            stops=[StopRefOut(sequence=s.sequence, stop_id=s.stop_id, name=s.name) for s in d.stops])
        for route in catalog for d in route.directions
    ]


def latest_event_time(db: Database) -> datetime | None:
    row = db.fetch_one(LATEST_EVENT_SQL)
    return row["latest"] if row else None


# ------------------------------------------------------------------ live state
# "Latest row per bus" is limited to a recent stretch of SIMULATOR time (anchored on each table's newest row, never now())
# so the query touches only the newest chunks. A bus silent for longer than the window drops out of the live list.
TELEMETRY_WINDOW_SEC = 900  # buses report every 5 s while running
STATE_WINDOW_SEC = 3600  # occupancy and predictions arrive only at stops, a few minutes apart

FLEET_SQL = """
WITH tel AS (
    SELECT DISTINCT ON (vehicle_id) * FROM vehicle_telemetry
    WHERE (%(vehicle_id)s::text IS NULL OR vehicle_id = %(vehicle_id)s)
      AND (%(route_id)s::text IS NULL OR route_id = %(route_id)s)
      AND (%(tel_window)s::int IS NULL
           OR event_timestamp >= (SELECT MAX(event_timestamp) FROM vehicle_telemetry) - %(tel_window)s * INTERVAL '1 second')
    ORDER BY vehicle_id, event_timestamp DESC
), occ AS (
    SELECT DISTINCT ON (vehicle_id) * FROM occupancy_state
    WHERE (%(vehicle_id)s::text IS NULL OR vehicle_id = %(vehicle_id)s)
      AND (%(route_id)s::text IS NULL OR route_id = %(route_id)s)
      AND (%(state_window)s::int IS NULL
           OR event_timestamp >= (SELECT MAX(event_timestamp) FROM occupancy_state) - %(state_window)s * INTERVAL '1 second')
    ORDER BY vehicle_id, event_timestamp DESC
), pred AS (
    SELECT DISTINCT ON (vehicle_id) * FROM predictions
    WHERE (%(vehicle_id)s::text IS NULL OR vehicle_id = %(vehicle_id)s)
      AND (%(route_id)s::text IS NULL OR route_id = %(route_id)s)
      AND (%(state_window)s::int IS NULL
           OR prediction_time >= (SELECT MAX(prediction_time) FROM predictions) - %(state_window)s * INTERVAL '1 second')
    ORDER BY vehicle_id, prediction_time DESC
)
SELECT tel.vehicle_id, tel.route_id, COALESCE(r.route_short_name, tel.route_id) AS route_name, tel.direction_id,
       tel.latitude, tel.longitude, tel.speed_kmph, tel.delay_sec, tel.vehicle_status,
       tel.event_timestamp AS telemetry_time, tel.stop_sequence,
       tel.current_stop_id, cs.stop_name AS current_stop_name, tel.next_stop_id, ns.stop_name AS next_stop_name,
       occ.current_occupancy, cap.total_capacity AS capacity, occ.occupancy_pct, occ.crowding_level, occ.headway_sec,
       occ.event_timestamp AS occupancy_time,
       pred.predicted_occupancy_pct, pred.predicted_crowding_level, pred.predicted_next_stop_id,
       ps.stop_name AS predicted_next_stop_name, pred.prediction_time
FROM tel
LEFT JOIN gtfs_routes r ON r.route_id = tel.route_id
LEFT JOIN gtfs_stops cs ON cs.stop_id = tel.current_stop_id
LEFT JOIN gtfs_stops ns ON ns.stop_id = tel.next_stop_id
LEFT JOIN occ ON occ.vehicle_id = tel.vehicle_id AND occ.direction_id = tel.direction_id
LEFT JOIN pred ON pred.vehicle_id = tel.vehicle_id AND pred.direction_id = tel.direction_id AND pred.current_stop_id = occ.stop_id
LEFT JOIN gtfs_stops ps ON ps.stop_id = pred.predicted_next_stop_id
LEFT JOIN LATERAL (
    SELECT total_capacity FROM passenger_flow p WHERE p.vehicle_id = tel.vehicle_id ORDER BY p.event_timestamp DESC LIMIT 1
) cap ON TRUE
ORDER BY tel.route_id, tel.vehicle_id
"""

OCCUPANCY_HISTORY_SQL = """
    SELECT o.event_timestamp AS time, o.stop_id, s.stop_name, o.stop_sequence, o.current_occupancy, o.occupancy_pct, o.crowding_level
    FROM occupancy_state o LEFT JOIN gtfs_stops s ON s.stop_id = o.stop_id
    WHERE o.vehicle_id = %(vehicle_id)s ORDER BY o.event_timestamp DESC LIMIT %(limit)s
"""
PREDICTION_HISTORY_SQL = """
    SELECT p.prediction_time AS time, p.current_stop_id, cs.stop_name AS current_stop_name, p.predicted_next_stop_id,
           ns.stop_name AS predicted_next_stop_name, p.predicted_occupancy_pct, p.predicted_crowding_level
    FROM predictions p
    LEFT JOIN gtfs_stops cs ON cs.stop_id = p.current_stop_id
    LEFT JOIN gtfs_stops ns ON ns.stop_id = p.predicted_next_stop_id
    WHERE p.vehicle_id = %(vehicle_id)s ORDER BY p.prediction_time DESC LIMIT %(limit)s
"""
ALERTS_SQL = """
    SELECT a.alert_id, a.created_at, a.route_id, r.route_short_name AS route_name, a.vehicle_id, a.stop_id, s.stop_name,
           a.alert_type, a.severity, a.occupancy_pct, a.predicted_occupancy_pct, a.message
    FROM alerts a
    LEFT JOIN gtfs_routes r ON r.route_id = a.route_id
    LEFT JOIN gtfs_stops s ON s.stop_id = a.stop_id
    WHERE (%(route_id)s::text IS NULL OR a.route_id = %(route_id)s)
    ORDER BY a.created_at DESC, a.alert_id LIMIT %(limit)s
"""
WINDOWS_SQL = """
    SELECT window_start, window_end, avg_occupancy_pct, total_boardings, total_alightings, max_delay_sec
    FROM window_aggregate WHERE route_id = %(route_id)s ORDER BY window_start DESC LIMIT %(limit)s
"""


def fleet_snapshot(db: Database, route_id: str | None = None) -> list[BusOut]:
    """The live fleet: the newest telemetry of every bus, with its latest occupancy and the forecast made at that stop."""
    params = {"vehicle_id": None, "route_id": route_id, "tel_window": TELEMETRY_WINDOW_SEC, "state_window": STATE_WINDOW_SEC}
    return [BusOut(**row) for row in db.fetch_all(FLEET_SQL, params)]


def bus_snapshot(db: Database, vehicle_id: str) -> BusOut | None:
    """One bus with no time window (its newest rows, however old), or None if it never reported."""
    params = {"vehicle_id": vehicle_id, "route_id": None, "tel_window": None, "state_window": None}
    rows = db.fetch_all(FLEET_SQL, params)
    return BusOut(**rows[0]) if rows else None


def vehicle_detail(db: Database, vehicle_id: str, history: int = 15) -> VehicleDetailOut | None:
    bus = bus_snapshot(db, vehicle_id)
    if bus is None:
        return None
    params = {"vehicle_id": vehicle_id, "limit": history}
    occupancy = [OccupancyPoint(**row) for row in reversed(db.fetch_all(OCCUPANCY_HISTORY_SQL, params))]
    predictions = [PredictionPoint(**row) for row in reversed(db.fetch_all(PREDICTION_HISTORY_SQL, params))]
    return VehicleDetailOut(bus=bus, occupancy_history=occupancy, prediction_history=predictions)


def recent_alerts(db: Database, limit: int = 50, route_id: str | None = None) -> list[AlertOut]:
    return [AlertOut(**row) for row in db.fetch_all(ALERTS_SQL, {"route_id": route_id, "limit": limit})]


def route_analytics(db: Database, route: RouteOut, windows: int = 12) -> RouteAnalyticsOut:
    rows = db.fetch_all(WINDOWS_SQL, {"route_id": route.route_id, "limit": windows})
    return RouteAnalyticsOut(
        route_id=route.route_id, route_name=route.short_name,
        windows=[WindowPoint(**row) for row in reversed(rows)], buses=fleet_snapshot(db, route.route_id))


class TripError(ValueError):
    """The requested leg or stops do not exist (the API answers 404 or 422)."""

    def __init__(self, message: str, status: int) -> None:
        super().__init__(message)
        self.status = status


STOP_TIMES_SQL = """
    SELECT vehicle_id, direction_id, current_stop_id, vehicle_status, MIN(event_timestamp) AS since
    FROM vehicle_telemetry
    WHERE route_id = %(route)s AND vehicle_status IN ('AT_STOP', 'COMPLETED')
      AND event_timestamp BETWEEN %(latest)s - %(window)s * INTERVAL '1 second' AND %(latest)s
    GROUP BY vehicle_id, direction_id, current_stop_id, vehicle_status
"""


def boarding_snapshot(db: Database, route_id: str) -> tuple[list[BusOut], datetime, dict[str, float]] | None:
    """Recover elapsed dwell and layover from recent event timestamps."""
    buses = fleet_snapshot(db, route_id)
    if not buses:
        return None
    latest = latest_event_time(db) or max(bus.telemetry_time for bus in buses)
    stopped = {bus.vehicle_id: bus for bus in buses if bus.vehicle_status in ("AT_STOP", "COMPLETED")}
    elapsed = {}
    if stopped:
        params = {"route": route_id, "latest": latest, "window": LAYOVER + MAX_AGE}
        for row in db.fetch_all(STOP_TIMES_SQL, params):
            bus = stopped.get(row["vehicle_id"])
            if bus and (bus.direction_id, bus.current_stop_id, bus.vehicle_status) == (
                row["direction_id"], row["current_stop_id"], row["vehicle_status"]
            ):
                elapsed[bus.vehicle_id] = (bus.telemetry_time - row["since"]).total_seconds()
    return buses, latest, elapsed


def plan_trip(
    db: Database, catalog: list[RouteOut], route_id: str, direction_id: int, from_seq: int, to_seq: int,
    approaching_count: int = 3,
) -> TripOut:
    """Separate catchable buses from those that already left the boarding stop."""
    route = next((r for r in catalog if r.route_id == route_id), None)
    leg = next((d for d in route.directions if d.direction_id == direction_id), None) if route else None
    if route is None or leg is None:
        raise TripError(f"unknown route {route_id!r} / direction {direction_id}", 404)
    by_sequence = {s.sequence: s for s in leg.stops}
    if from_seq not in by_sequence or to_seq not in by_sequence:
        raise TripError(f"stop numbers must be between 1 and {len(leg.stops)} for this leg", 422)
    if from_seq >= to_seq:
        raise TripError("the From stop must come before the To stop in the direction of travel", 422)
    snapshot = boarding_snapshot(db, route_id)
    coming = boarding_options(route, leg, by_sequence[from_seq], *snapshot, approaching_count) if snapshot else []
    buses = snapshot[0] if snapshot else []
    on_leg = [
        b for b in buses if b.direction_id == direction_id and b.vehicle_status != "COMPLETED"
        and from_seq <= b.stop_sequence <= to_seq
        and not (b.stop_sequence == from_seq and b.vehicle_status == "AT_STOP")
    ]
    return TripOut(
        route_id=route.route_id, route_name=route.short_name, direction_id=direction_id, headsign=leg.headsign,
        from_stop=by_sequence[from_seq], to_stop=by_sequence[to_seq],
        stops=[s for s in leg.stops if from_seq <= s.sequence <= to_seq],
        buses_on_leg=sorted(on_leg, key=lambda b: b.stop_sequence),
        approaching=coming)
