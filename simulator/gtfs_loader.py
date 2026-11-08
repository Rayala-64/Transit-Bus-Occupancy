"""Turn the raw BMTC GTFS feed into clean reference files for the simulator.

For each configured route and direction this picks one representative trip,
measures its shape with Haversine distances, and places every stop on that shape.

Run with:  python -m simulator.gtfs_loader
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from simulator.models.config import RouteConfig, load_config

logger = logging.getLogger(__name__)

EARTH_RADIUS_M = 6_371_000.0
DIRECTIONS = ("0", "1")
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday"]
REQUIRED_COLUMNS = {
    "routes.txt": ["route_id", "route_short_name", "route_long_name"],
    "trips.txt": ["route_id", "service_id", "direction_id", "shape_id", "trip_id", "trip_headsign"],
    "stop_times.txt": ["trip_id", "arrival_time", "departure_time", "stop_id", "stop_sequence"],
    "stops.txt": ["stop_id", "stop_name", "stop_lat", "stop_lon"],
    "shapes.txt": ["shape_id", "shape_pt_lat", "shape_pt_lon", "shape_pt_sequence"],
    "calendar.txt": ["service_id", *WEEKDAYS],
}


class GTFSDataError(Exception):
    """The feed is missing data, or the data breaks a rule the simulator relies on."""


@dataclass(frozen=True)
class ProcessedFeed:
    routes: pd.DataFrame
    trips: pd.DataFrame
    stops: pd.DataFrame
    stop_visits: pd.DataFrame
    shapes: pd.DataFrame
    summary: dict


def haversine_m(lat1, lon1, lat2, lon2):
    """Great-circle distance in metres. Accepts scalars or NumPy arrays."""
    phi1, phi2 = np.radians(lat1), np.radians(lat2)
    half_dphi = (phi2 - phi1) / 2
    half_dlambda = np.radians(np.subtract(lon2, lon1)) / 2
    a = np.sin(half_dphi) ** 2 + np.cos(phi1) * np.cos(phi2) * np.sin(half_dlambda) ** 2
    return 2 * EARTH_RADIUS_M * np.arcsin(np.sqrt(a))


def parse_gtfs_time(values: pd.Series) -> np.ndarray:
    """Convert HH:MM:SS to seconds. GTFS hours can exceed 24 for after-midnight trips."""
    parts = values.str.strip().str.split(":", expand=True).astype(int)
    return (parts[0] * 3600 + parts[1] * 60 + parts[2]).to_numpy()


def read_table(raw_dir: Path, filename: str) -> pd.DataFrame:
    """Read one GTFS file as strings. utf-8-sig also handles a leading byte-order mark."""
    path = raw_dir / filename
    if not path.exists():
        raise GTFSDataError(f"Missing GTFS file: {path}")
    table = pd.read_csv(path, dtype=str, encoding="utf-8-sig")
    missing = set(REQUIRED_COLUMNS[filename]) - set(table.columns)
    if missing:
        raise GTFSDataError(f"{filename} is missing columns: {sorted(missing)}")
    return table


def build_shape(points: pd.DataFrame) -> pd.DataFrame:
    """Order one shape's points and add cum_dist_m.

    Repeated consecutive points are removed so that cum_dist_m strictly increases.
    The route manager divides by the length of each segment, so none can be zero.
    """
    ordered = points.sort_values("shape_pt_sequence").reset_index(drop=True)
    lat = ordered["shape_pt_lat"].to_numpy()
    lon = ordered["shape_pt_lon"].to_numpy()
    segment_m = haversine_m(lat[:-1], lon[:-1], lat[1:], lon[1:])

    keep = np.r_[True, segment_m > 0]
    ordered = ordered[keep].reset_index(drop=True)
    if len(ordered) < 2:
        raise GTFSDataError(f"Shape {points['shape_id'].iloc[0]} has fewer than 2 distinct points")

    ordered["cum_dist_m"] = np.r_[0.0, np.cumsum(segment_m[segment_m > 0])]
    return ordered


def snap_stops_to_shape(
    stop_lats: np.ndarray,
    stop_lons: np.ndarray,
    shape_lats: np.ndarray,
    shape_lons: np.ndarray,
    cum_dist_m: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """Find how far along the shape each stop sits, and how far off the line it is.

    Stops are projected onto the line between shape points, not onto the nearest
    point, because shape points here can be over 1 km apart. The search only moves
    forward, so a route that doubles back cannot place a stop behind the previous one.

    Returns (distance along shape in metres, distance from the line in metres).
    """
    along = np.empty(len(stop_lats))
    offset = np.empty(len(stop_lats))
    metres_per_radian = EARTH_RADIUS_M
    first_segment, first_fraction = 0, 0.0

    for i, (stop_lat, stop_lon) in enumerate(zip(stop_lats, stop_lons)):
        # Over a few km the Earth is flat enough to work in x/y metres around the stop.
        scale_x = metres_per_radian * np.cos(np.radians(stop_lat))
        x = np.radians(shape_lons - stop_lon) * scale_x
        y = np.radians(shape_lats - stop_lat) * metres_per_radian

        ax, ay = x[first_segment:-1], y[first_segment:-1]
        dx, dy = x[first_segment + 1 :] - ax, y[first_segment + 1 :] - ay

        fractions = np.clip(-(ax * dx + ay * dy) / (dx * dx + dy * dy), 0.0, 1.0)
        fractions[0] = max(fractions[0], first_fraction)
        distances = np.hypot(ax + fractions * dx, ay + fractions * dy)

        best = int(np.argmin(distances))
        segment = first_segment + best
        fraction = float(fractions[best])
        along[i] = cum_dist_m[segment] + fraction * (cum_dist_m[segment + 1] - cum_dist_m[segment])
        offset[i] = float(distances[best])
        first_segment, first_fraction = segment, fraction

    return along, offset


def select_representative_trip(trips: pd.DataFrame, stop_times: pd.DataFrame) -> pd.Series:
    """Pick the trip that best represents one route direction.

    Uses the most common stop pattern, then the most common shape on that pattern,
    then the lowest trip_id. Every tie is broken explicitly so the choice repeats.
    Trips with fewer than 2 stops are feed errors and are ignored.
    """
    candidates = stop_times[stop_times["trip_id"].isin(trips["trip_id"])]
    patterns = candidates.groupby("trip_id", sort=False)["stop_id"].agg(tuple)
    patterns = patterns[patterns.map(len) >= 2]
    if patterns.empty:
        raise GTFSDataError("No trip with at least 2 stops")

    counts = Counter(patterns)
    best_pattern = max(counts, key=lambda p: (counts[p], len(p), p))
    trip_ids = patterns[patterns == best_pattern].index

    matching = trips[trips["trip_id"].isin(trip_ids)]
    shape_counts = matching["shape_id"].value_counts()
    top_shapes = shape_counts[shape_counts == shape_counts.max()].index
    on_best_shape = matching[matching["shape_id"] == min(top_shapes)]

    best_trip_id = min(on_best_shape["trip_id"], key=lambda t: (len(t), t))
    return on_best_shape[on_best_shape["trip_id"] == best_trip_id].iloc[0]


def peak_trips_in_progress(starts: np.ndarray, ends: np.ndarray) -> tuple[int, int]:
    """Return (largest number of overlapping trips, second of day it first happens).

    This estimates buses on the road at the busiest moment. A trip that ends exactly
    when another starts does not count as overlapping.
    """
    valid = ends > starts
    if not valid.any():
        return 0, 0
    times = np.concatenate([starts[valid], ends[valid]])
    deltas = np.concatenate([np.ones(valid.sum(), int), -np.ones(valid.sum(), int)])
    order = np.lexsort((deltas, times))  # at equal times, ends (-1) sort before starts
    running = np.cumsum(deltas[order])
    peak_index = int(np.argmax(running))
    return int(running[peak_index]), int(times[order][peak_index])


def _weekday_trips(trips: pd.DataFrame, calendar: pd.DataFrame) -> pd.DataFrame:
    runs_on_weekday = calendar[WEEKDAYS].astype(int).any(axis=1)
    return trips[trips["service_id"].isin(calendar.loc[runs_on_weekday, "service_id"])]


def _trip_timing(stop_times: pd.DataFrame) -> pd.DataFrame:
    grouped = stop_times.groupby("trip_id", sort=False)
    return pd.DataFrame(
        {
            "start_sec": grouped["departure_sec"].first(),
            "end_sec": grouped["arrival_sec"].last(),
            "num_stops": grouped.size(),
        }
    )


def _build_leg(
    route: RouteConfig,
    direction: str,
    trips: pd.DataFrame,
    stop_times: pd.DataFrame,
    stops: pd.DataFrame,
    shape_points: pd.DataFrame,
    max_snap_m: float,
) -> tuple[pd.Series, pd.DataFrame, pd.DataFrame]:
    label = f"{route.short_name} direction {direction}"
    try:
        trip = select_representative_trip(trips, stop_times)
    except GTFSDataError as error:
        raise GTFSDataError(f"{label}: {error}") from error

    points = shape_points[shape_points["shape_id"] == trip["shape_id"]]
    if points.empty:
        raise GTFSDataError(f"{label}: shape {trip['shape_id']} not found in shapes.txt")
    shape = build_shape(points)

    visits = stop_times[stop_times["trip_id"] == trip["trip_id"]].reset_index(drop=True)
    visits = visits.join(stops.set_index("stop_id"), on="stop_id", validate="many_to_one")
    if visits["stop_lat"].isna().any():
        missing = visits.loc[visits["stop_lat"].isna(), "stop_id"].tolist()
        raise GTFSDataError(f"{label}: stops not found in stops.txt: {missing}")

    along, offset = snap_stops_to_shape(
        visits["stop_lat"].to_numpy(),
        visits["stop_lon"].to_numpy(),
        shape["shape_pt_lat"].to_numpy(),
        shape["shape_pt_lon"].to_numpy(),
        shape["cum_dist_m"].to_numpy(),
    )
    if offset.max() > max_snap_m:
        worst = visits["stop_id"].iloc[int(offset.argmax())]
        raise GTFSDataError(
            f"{label}: stop {worst} is {offset.max():.0f} m from the route line "
            f"(limit {max_snap_m:.0f} m)"
        )
    if not (np.diff(along) > 0).all():
        raise GTFSDataError(f"{label}: two consecutive stops have the same position on the shape")

    result = pd.DataFrame(
        {
            "route_id": route.gtfs_route_id,
            "direction_id": int(direction),
            "stop_sequence": np.arange(1, len(visits) + 1),
            "stop_id": visits["stop_id"],
            "scheduled_offset_sec": visits["arrival_sec"] - visits["arrival_sec"].iloc[0],
            "shape_dist_traveled_m": along,
            "off_shape_m": offset,
        }
    )
    return trip, shape, result


def process_feed(raw_dir: Path, routes: list[RouteConfig], max_snap_m: float) -> ProcessedFeed:
    """Extract and validate the configured routes from a raw GTFS folder."""
    tables = {name: read_table(raw_dir, name) for name in REQUIRED_COLUMNS}
    route_ids = [route.gtfs_route_id for route in routes]

    route_table = tables["routes.txt"]
    route_table = route_table[route_table["route_id"].isin(route_ids)]
    trips = tables["trips.txt"]
    trips = _weekday_trips(trips[trips["route_id"].isin(route_ids)], tables["calendar.txt"])
    for route_id in route_ids:
        if route_id not in set(route_table["route_id"]):
            raise GTFSDataError(f"Route id {route_id} is not in routes.txt")
        if route_id not in set(trips["route_id"]):
            raise GTFSDataError(f"Route id {route_id} has no weekday trips")

    stop_times = tables["stop_times.txt"]
    stop_times = stop_times[stop_times["trip_id"].isin(trips["trip_id"])].copy()
    stop_times["stop_sequence"] = stop_times["stop_sequence"].astype(int)
    stop_times["arrival_sec"] = parse_gtfs_time(stop_times["arrival_time"])
    stop_times["departure_sec"] = parse_gtfs_time(stop_times["departure_time"])
    stop_times = stop_times.sort_values(["trip_id", "stop_sequence"])
    timing = _trip_timing(stop_times)

    stops = tables["stops.txt"].astype({"stop_lat": float, "stop_lon": float})
    stops = stops[["stop_id", "stop_name", "stop_lat", "stop_lon"]]

    shape_points = tables["shapes.txt"]
    shape_points = shape_points[shape_points["shape_id"].isin(trips["shape_id"])].astype(
        {"shape_pt_lat": float, "shape_pt_lon": float, "shape_pt_sequence": int}
    )

    route_rows, leg_rows, visit_frames, shape_frames, route_summaries = [], [], [], [], []
    for route in routes:
        info = route_table[route_table["route_id"] == route.gtfs_route_id].iloc[0]
        if info["route_short_name"] != route.short_name:
            raise GTFSDataError(
                f"Route id {route.gtfs_route_id} is {info['route_short_name']!r} in the feed, "
                f"but the config says {route.short_name!r}"
            )
        route_rows.append(
            {
                "route_key": route.key,
                "route_id": route.gtfs_route_id,
                "route_short_name": info["route_short_name"],
                "route_long_name": info["route_long_name"],
            }
        )

        route_trips = trips[trips["route_id"] == route.gtfs_route_id]
        legs = []
        for direction in DIRECTIONS:
            direction_trips = route_trips[route_trips["direction_id"] == direction]
            if direction_trips.empty:
                raise GTFSDataError(f"{route.short_name} has no trips in direction {direction}")

            trip, shape, visits = _build_leg(
                route, direction, direction_trips, stop_times, stops, shape_points, max_snap_m
            )
            visit_frames.append(visits)
            shape_frames.append(shape)

            leg_length_m = float(
                visits["shape_dist_traveled_m"].iloc[-1] - visits["shape_dist_traveled_m"].iloc[0]
            )
            valid_ids = timing.index.intersection(direction_trips["trip_id"])
            valid_timing = timing.loc[valid_ids]
            valid_timing = valid_timing[valid_timing["num_stops"] >= 2]

            leg = {
                "route_id": route.gtfs_route_id,
                "direction_id": int(direction),
                "trip_id": trip["trip_id"],
                "shape_id": trip["shape_id"],
                "trip_headsign": trip["trip_headsign"],
                "num_stops": len(visits),
                "leg_length_m": round(leg_length_m, 2),
            }
            leg_rows.append(leg)

            summary = dict(leg)
            summary["trips_per_day"] = len(valid_timing)
            summary["avg_trip_min"] = round(
                float((valid_timing["end_sec"] - valid_timing["start_sec"]).mean()) / 60, 1
            )
            summary["max_off_shape_m"] = round(float(visits["off_shape_m"].max()), 1)
            if "shape_dist_traveled" in shape.columns and shape["shape_dist_traveled"].notna().all():
                summary["feed_shape_length_m"] = round(
                    float(shape["shape_dist_traveled"].astype(float).iloc[-1]), 1
                )
            summary["computed_shape_length_m"] = round(float(shape["cum_dist_m"].iloc[-1]), 1)
            legs.append(summary)

        all_trip_ids = timing.index.intersection(route_trips["trip_id"])
        peak, peak_second = peak_trips_in_progress(
            timing.loc[all_trip_ids, "start_sec"].to_numpy(),
            timing.loc[all_trip_ids, "end_sec"].to_numpy(),
        )
        route_summaries.append(
            {
                "route_key": route.key,
                "route_id": route.gtfs_route_id,
                "route_short_name": route.short_name,
                "route_long_name": info["route_long_name"],
                "peak_trips_in_progress": peak,
                "peak_time": f"{peak_second // 3600:02d}:{peak_second % 3600 // 60:02d}",
                "legs": legs,
            }
        )

    stop_visits = pd.concat(visit_frames, ignore_index=True)
    used = stops[stops["stop_id"].isin(stop_visits["stop_id"])]
    used_shapes = pd.concat(shape_frames, ignore_index=True).drop_duplicates(
        ["shape_id", "shape_pt_sequence"]
    )
    used_shapes = used_shapes[
        ["shape_id", "shape_pt_sequence", "shape_pt_lat", "shape_pt_lon", "cum_dist_m"]
    ]

    both_directions = stop_visits.groupby("stop_id")["direction_id"].nunique()
    summary = {
        "unique_physical_stops": int(stop_visits["stop_id"].nunique()),
        "directional_stop_visits": len(stop_visits),
        "stops_used_in_both_directions": int((both_directions == 2).sum()),
        "routes": route_summaries,
    }
    return ProcessedFeed(
        routes=pd.DataFrame(route_rows),
        trips=pd.DataFrame(leg_rows),
        stops=used.sort_values("stop_id").reset_index(drop=True),
        stop_visits=stop_visits,
        shapes=used_shapes.reset_index(drop=True),
        summary=summary,
    )


def _feed_provenance(raw_dir: Path) -> dict:
    """Record exactly which feed produced the output, so a run can be reproduced."""
    provenance: dict = {
        "source": "https://github.com/Vonter/bmtc-gtfs (unofficial, from the Namma BMTC app)",
        "licence": "ODbL 1.0",
    }
    feed_info = raw_dir / "feed_info.txt"
    if feed_info.exists():
        provenance["feed_version"] = pd.read_csv(
            feed_info, dtype=str, encoding="utf-8-sig"
        )["feed_version"].iloc[0]
    archive = raw_dir / "bmtc.zip"
    if archive.exists():
        provenance["zip_sha256"] = hashlib.sha256(archive.read_bytes()).hexdigest()
    return provenance


def write_outputs(feed: ProcessedFeed, raw_dir: Path, output_dir: Path) -> None:
    """Write the reference CSVs and a manifest describing how they were made."""
    output_dir.mkdir(parents=True, exist_ok=True)
    feed.routes.to_csv(output_dir / "routes.csv", index=False, encoding="utf-8")
    feed.trips.to_csv(output_dir / "trips.csv", index=False, encoding="utf-8")
    feed.stops.to_csv(output_dir / "stops.csv", index=False, encoding="utf-8")
    feed.stop_visits.to_csv(output_dir / "route_stop_visits.csv", index=False, encoding="utf-8")
    feed.shapes.to_csv(output_dir / "shapes.csv", index=False, encoding="utf-8")

    manifest = {"feed": _feed_provenance(raw_dir), "summary": feed.summary}
    with (output_dir / "manifest.json").open("w", encoding="utf-8") as handle:
        json.dump(manifest, handle, indent=2, ensure_ascii=False)


def format_summary(summary: dict, buses_per_route: int) -> str:
    """Render the human-readable report printed after processing."""
    lines = [
        f"Unique physical stops:     {summary['unique_physical_stops']}",
        f"Directional stop visits:   {summary['directional_stop_visits']}",
        f"Stops used in both dirs:   {summary['stops_used_in_both_directions']}",
        "",
    ]
    for route in summary["routes"]:
        lines.append(f"{route['route_key']}  {route['route_short_name']}  {route['route_long_name']}")
        for leg in route["legs"]:
            lines.append(
                f"  dir {leg['direction_id']} to {leg['trip_headsign']}: "
                f"{leg['num_stops']} stops, {leg['leg_length_m'] / 1000:.1f} km, "
                f"{leg['trips_per_day']} trips/day, avg {leg['avg_trip_min']:.0f} min, "
                f"furthest stop {leg['max_off_shape_m']:.0f} m off line"
            )
        lines.append(
            f"  fleet: about {route['peak_trips_in_progress']} buses at peak "
            f"({route['peak_time']}, estimated from timetable); simulating {buses_per_route}"
        )
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Process the raw BMTC GTFS feed.")
    parser.add_argument("--config", default="config/sim_config.yaml")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    sys.stdout.reconfigure(encoding="utf-8")  # route names contain the character ⇔

    config = load_config(args.config)
    logger.info("Reading GTFS from %s", config.gtfs.raw_dir)
    try:
        feed = process_feed(config.gtfs.raw_dir, config.routes, config.gtfs.max_stop_snap_m)
    except GTFSDataError as error:
        logger.error("GTFS processing failed: %s", error)
        raise SystemExit(1) from error

    write_outputs(feed, config.gtfs.raw_dir, config.gtfs.processed_dir)
    logger.info("Wrote reference files to %s", config.gtfs.processed_dir)
    print(format_summary(feed.summary, config.fleet.buses_per_route))


if __name__ == "__main__":
    main()
