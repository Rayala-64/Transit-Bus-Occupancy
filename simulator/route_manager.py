"""Route geometry: turns "distance travelled" into a map position.

A bus only needs to know how far it has driven along its leg. This module
answers: where is that on the map, and where are the stops?

Data flow: data/gtfs_processed/*.csv  ->  Leg objects  ->  position_at(distance).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

ORIGIN, HUB, DESTINATION = "origin", "hub", "destination"


class RouteDataError(Exception):
    """The processed GTFS files are missing or inconsistent."""


@dataclass(frozen=True)
class Leg:
    """One direction of one route (a single trip from first to last stop)."""

    route_id: str
    direction_id: int
    trip_id: str
    shape_id: str
    headsign: str
    lats: np.ndarray  # shape points
    lons: np.ndarray
    cum_dist_m: np.ndarray  # distance from the start to each shape point
    stop_ids: tuple[str, ...]
    stop_names: tuple[str, ...]
    stop_dist_m: np.ndarray  # distance from the start to each stop
    stop_offset_sec: np.ndarray  # timetable time of each stop from the first stop

    @property
    def length_m(self) -> float:
        return float(self.cum_dist_m[-1])

    @property
    def num_stops(self) -> int:
        return len(self.stop_ids)

    def position_at(self, distance_m: float) -> tuple[float, float]:
        """Return (lat, lon) after driving `distance_m` along the leg.

        Linear interpolation between the two shape points around the distance.
        np.interp uses a binary search, so each lookup is O(log N). Distances
        outside the leg are clamped to the first or last point.
        """
        lat = np.interp(distance_m, self.cum_dist_m, self.lats)
        lon = np.interp(distance_m, self.cum_dist_m, self.lons)
        return float(lat), float(lon)

    def stop_position(self, index: int) -> tuple[float, float]:
        """Map position of the stop at 0-based `index`, on the route line."""
        return self.position_at(float(self.stop_dist_m[index]))

    def band(self, index: int) -> str:
        """Origin / hub / destination band of a stop (first, middle, last third)."""
        share = index / self.num_stops
        if share < 1 / 3:
            return ORIGIN
        if share < 2 / 3:
            return HUB
        return DESTINATION


class RouteManager:
    """Loads the legs of the configured routes from data/gtfs_processed."""

    def __init__(self, processed_dir: str | Path, route_ids: list[str]) -> None:
        folder = Path(processed_dir)
        tables = {}
        for name in ["trips", "stops", "route_stop_visits", "shapes"]:
            path = folder / f"{name}.csv"
            if not path.exists():
                raise RouteDataError(f"{path} not found. Run: python -m simulator.gtfs_loader")
            tables[name] = pd.read_csv(path, dtype={"route_id": str, "stop_id": str}, encoding="utf-8")

        stop_names = tables["stops"].set_index("stop_id")["stop_name"]
        shapes = {sid: grp.sort_values("shape_pt_sequence") for sid, grp in tables["shapes"].groupby("shape_id")}
        self._legs: dict[tuple[str, int], Leg] = {}

        for trip in tables["trips"].itertuples():
            if trip.route_id not in route_ids:
                continue
            visits = tables["route_stop_visits"]
            visits = visits[(visits["route_id"] == trip.route_id) & (visits["direction_id"] == trip.direction_id)]
            visits = visits.sort_values("stop_sequence")
            shape = shapes.get(trip.shape_id)
            if shape is None or visits.empty:
                raise RouteDataError(f"route {trip.route_id} direction {trip.direction_id} has no shape or stops")
            self._legs[(trip.route_id, int(trip.direction_id))] = Leg(
                route_id=trip.route_id,
                direction_id=int(trip.direction_id),
                trip_id=str(trip.trip_id),
                shape_id=str(trip.shape_id),
                headsign=str(trip.trip_headsign),
                lats=shape["shape_pt_lat"].to_numpy(),
                lons=shape["shape_pt_lon"].to_numpy(),
                cum_dist_m=shape["cum_dist_m"].to_numpy(),
                stop_ids=tuple(visits["stop_id"]),
                stop_names=tuple(stop_names.loc[visits["stop_id"]]),
                stop_dist_m=visits["shape_dist_traveled_m"].to_numpy(),
                stop_offset_sec=visits["scheduled_offset_sec"].to_numpy(),
            )

        for route_id in route_ids:
            for direction in (0, 1):
                if (route_id, direction) not in self._legs:
                    raise RouteDataError(f"route {route_id} direction {direction} missing from processed data")

    def leg(self, route_id: str, direction_id: int) -> Leg:
        return self._legs[(route_id, direction_id)]
