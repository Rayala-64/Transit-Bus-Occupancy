"""Response models: the contract between the API and the dashboard (mirrored by frontend/src/types/transit.ts)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict


class ApiModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class StopOut(ApiModel):
    sequence: int
    stop_id: str
    name: str
    lat: float
    lon: float
    cum_dist_m: float


class DirectionOut(ApiModel):
    direction_id: Literal[0, 1]
    headsign: str | None
    shape_id: str
    stops: list[StopOut]
    polyline: list[tuple[float, float]]  # [lat, lon] pairs, in driving order


class RouteOut(ApiModel):
    route_id: str
    short_name: str
    long_name: str | None
    directions: list[DirectionOut]


class StopRefOut(ApiModel):
    sequence: int
    stop_id: str
    name: str


class LegStopsOut(ApiModel):
    """The stops of one leg (route + direction), without map geometry: what the From/To picker needs."""

    route_id: str
    route_name: str
    direction_id: Literal[0, 1]
    headsign: str | None
    stops: list[StopRefOut]


class HealthOut(ApiModel):
    status: Literal["ok", "degraded"]
    db: Literal["up", "down"]
    latest_event_time: datetime | None


CrowdingLevelName = Literal["LOW", "MODERATE", "HIGH"]


class BusOut(ApiModel):
    """One bus: where it is (telemetry, every 5 s), how full it is (as of its last stop) and the model's forecast."""

    vehicle_id: str
    route_id: str
    route_name: str
    direction_id: Literal[0, 1]
    latitude: float
    longitude: float
    speed_kmph: float
    delay_sec: int
    vehicle_status: str
    telemetry_time: datetime
    stop_sequence: int
    current_stop_id: str
    current_stop_name: str | None
    next_stop_id: str | None
    next_stop_name: str | None
    # occupancy: None until the bus has reached its first stop with passenger data
    current_occupancy: int | None
    capacity: int | None
    occupancy_pct: float | None
    crowding_level: CrowdingLevelName | None
    headway_sec: float | None
    occupancy_time: datetime | None
    # prediction for the NEXT stop: None when there is none (first stops, or the stop before the last)
    predicted_occupancy_pct: float | None
    predicted_crowding_level: CrowdingLevelName | None
    predicted_next_stop_id: str | None
    predicted_next_stop_name: str | None
    prediction_time: datetime | None


class OccupancyPoint(ApiModel):
    time: datetime
    stop_id: str
    stop_name: str | None
    stop_sequence: int
    current_occupancy: int
    occupancy_pct: float
    crowding_level: CrowdingLevelName


class PredictionPoint(ApiModel):
    time: datetime
    current_stop_id: str
    current_stop_name: str | None
    predicted_next_stop_id: str
    predicted_next_stop_name: str | None
    predicted_occupancy_pct: float
    predicted_crowding_level: CrowdingLevelName


class VehicleDetailOut(ApiModel):
    bus: BusOut
    occupancy_history: list[OccupancyPoint]  # oldest first, last 15 stops
    prediction_history: list[PredictionPoint]  # oldest first, last 15


class AlertOut(ApiModel):
    alert_id: str
    created_at: datetime
    route_id: str
    route_name: str | None
    vehicle_id: str
    stop_id: str
    stop_name: str | None
    alert_type: str
    severity: str
    occupancy_pct: float
    predicted_occupancy_pct: float | None
    message: str


class WindowPoint(ApiModel):
    window_start: datetime
    window_end: datetime
    avg_occupancy_pct: float
    total_boardings: int
    total_alightings: int
    max_delay_sec: int | None


class RouteAnalyticsOut(ApiModel):
    route_id: str
    route_name: str
    windows: list[WindowPoint]  # oldest first
    buses: list[BusOut]  # the route's buses with their forecasts


class ApproachingBus(ApiModel):
    bus: BusOut
    stops_away: int
    eta_minutes: int | None = None
    boarding_status: Literal["approaching", "turnaround", "boarding", "unavailable"] = "approaching"


class TripOut(ApiModel):
    route_id: str
    route_name: str
    direction_id: Literal[0, 1]
    headsign: str | None
    from_stop: StopOut
    to_stop: StopOut
    stops: list[StopOut]  # From..To inclusive
    buses_on_leg: list[BusOut]  # between From and To right now
    approaching: list[ApproachingBus]  # up to 3 buses the passenger can board, including terminal returns
