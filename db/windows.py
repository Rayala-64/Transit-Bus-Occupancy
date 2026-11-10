"""Five-minute route summaries (table window_aggregate), recomputed from the stored raw events.

Why recompute instead of adding up as batches arrive: adding is not safe when Spark replays a batch (the same
numbers would be added twice), and late events inside the watermark would be missed. Recomputing the touched
windows from passenger_flow and vehicle_telemetry always gives the true answer, and doing it twice changes nothing.
TimescaleDB's time_bucket() does the grouping.

A window row has the average occupancy % at the stops of that window, the passengers who boarded and alighted, and
the largest delay reported by that route's buses in the same window (NULL if no telemetry arrived).
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime

WINDOW_SECONDS = 300

REFRESH_SQL = f"""
INSERT INTO window_aggregate (window_start, window_end, route_id, avg_occupancy_pct, total_boardings, total_alightings, max_delay_sec)
SELECT p.window_start, p.window_start + INTERVAL '{WINDOW_SECONDS} seconds', p.route_id,
       p.avg_pct, p.boardings, p.alightings, d.max_delay
FROM (
    SELECT time_bucket(INTERVAL '{WINDOW_SECONDS} seconds', event_timestamp) AS window_start, route_id,
           (AVG(100.0 * current_occupancy / total_capacity))::double precision AS avg_pct,
           SUM(boarding_count)::integer AS boardings, SUM(alighting_count)::integer AS alightings
    FROM passenger_flow
    WHERE event_timestamp >= %(low)s AND event_timestamp < %(high)s
    GROUP BY 1, 2
) p
LEFT JOIN (
    SELECT time_bucket(INTERVAL '{WINDOW_SECONDS} seconds', event_timestamp) AS window_start, route_id,
           MAX(delay_sec) AS max_delay
    FROM vehicle_telemetry
    WHERE event_timestamp >= %(low)s AND event_timestamp < %(high)s
    GROUP BY 1, 2
) d ON d.window_start = p.window_start AND d.route_id = p.route_id
ON CONFLICT (route_id, window_start, window_end) DO UPDATE SET
    avg_occupancy_pct = EXCLUDED.avg_occupancy_pct, total_boardings = EXCLUDED.total_boardings,
    total_alightings = EXCLUDED.total_alightings, max_delay_sec = EXCLUDED.max_delay_sec
"""


def window_bounds(timestamps: Iterable[datetime]) -> tuple[datetime, datetime] | None:
    """[low, high) covering every 5-minute window that contains one of the timestamps. None if there are none.

    Windows start on multiples of 5 minutes of the clock, the same grid as time_bucket().
    """
    stamps = list(timestamps)
    if not stamps:
        return None
    low = int(min(stamps).timestamp()) // WINDOW_SECONDS * WINDOW_SECONDS
    high = int(max(stamps).timestamp()) // WINDOW_SECONDS * WINDOW_SECONDS + WINDOW_SECONDS
    return datetime.fromtimestamp(low, UTC), datetime.fromtimestamp(high, UTC)


def refresh_windows(cursor, low: datetime, high: datetime) -> None:
    """Recompute every window that starts in [low, high). Runs inside the caller's transaction."""
    cursor.execute(REFRESH_SQL, {"low": low, "high": high})
