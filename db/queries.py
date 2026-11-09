"""Read queries the streaming job needs at start-up."""

from __future__ import annotations

from psycopg2.extensions import connection as Connection

PASSENGER_COLUMNS = (
    "event_id", "event_timestamp", "vehicle_id", "route_id", "direction_id", "stop_id", "stop_sequence",
    "boarding_count", "alighting_count", "current_occupancy", "total_capacity",
)


def recent_passenger_visits(conn: Connection, hours: float) -> list[dict]:
    """Passenger events from the last `hours` of EVENT time (counted back from the newest stored event), oldest first.

    Used to rebuild the in-memory feature state after a restart (Phase 3 PRD D2). Counting back from the newest
    stored event, not from the wall clock, keeps it correct for the simulator's own clock.
    """
    with conn.cursor() as cursor:
        cursor.execute(
            f"SELECT {', '.join(PASSENGER_COLUMNS)} FROM passenger_flow "
            "WHERE event_timestamp >= (SELECT MAX(event_timestamp) FROM passenger_flow) - make_interval(secs => %s) "
            "ORDER BY event_timestamp, vehicle_id",
            (hours * 3600,),
        )
        return [dict(zip(PASSENGER_COLUMNS, row)) for row in cursor.fetchall()]
