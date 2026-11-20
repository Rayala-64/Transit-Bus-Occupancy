"""Live-state endpoints: fleet snapshot, one bus, alerts, route analytics and the From/To trip view."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query

from backend import queries
from backend.catalog import RouteCatalog
from backend.db import Database
from backend.deps import get_catalog, get_db
from backend.schemas import AlertOut, BusOut, RouteAnalyticsOut, TripOut, VehicleDetailOut

router = APIRouter(prefix="/api", tags=["live"])

VEHICLE_PATTERN = r"^BMTC_R[1-9]_\d{2}$"


@router.get("/fleet/live", response_model=list[BusOut])
def fleet_live(route_id: str | None = None, db: Database = Depends(get_db)):
    """Every bus that reported recently: position, speed, delay, current occupancy and the forecast for its next stop."""
    return queries.fleet_snapshot(db, route_id)


@router.get("/vehicles/{vehicle_id}", response_model=VehicleDetailOut)
def vehicle(vehicle_id: Annotated[str, Path(pattern=VEHICLE_PATTERN)], db: Database = Depends(get_db)):
    """One bus with its last 15 stops of occupancy and its last 15 forecasts (for the chart)."""
    detail = queries.vehicle_detail(db, vehicle_id)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"no data for bus {vehicle_id}")
    return detail


@router.get("/alerts", response_model=list[AlertOut])
def alerts(
    limit: Annotated[int, Query(ge=1, le=200)] = 50, route_id: str | None = None, db: Database = Depends(get_db),
):
    """Overcrowding alerts, newest first."""
    return queries.recent_alerts(db, limit, route_id)


@router.get("/routes/{route_id}/analytics", response_model=RouteAnalyticsOut)
def route_analytics(
    route_id: str, windows: Annotated[int, Query(ge=1, le=72)] = 12,
    db: Database = Depends(get_db), catalog: RouteCatalog = Depends(get_catalog),
):
    """The last N five-minute summaries of a route (average load, boardings, alightings) and its buses' forecasts."""
    route = next((r for r in catalog.get(db) if r.route_id == route_id), None)
    if route is None:
        raise HTTPException(status_code=404, detail=f"unknown route {route_id}")
    return queries.route_analytics(db, route, windows)


@router.get("/trip", response_model=TripOut)
def trip(
    route_id: str, direction_id: Annotated[int, Query(ge=0, le=1)], from_seq: Annotated[int, Query(ge=1)],
    to_seq: Annotated[int, Query(ge=1)], db: Database = Depends(get_db), catalog: RouteCatalog = Depends(get_catalog),
):
    """The chosen stretch of a route: its stops, the buses on it now, and the nearest buses still to arrive."""
    try:
        return queries.plan_trip(db, catalog.get(db), route_id, direction_id, from_seq, to_seq)
    except queries.TripError as error:
        raise HTTPException(status_code=error.status, detail=str(error)) from error
