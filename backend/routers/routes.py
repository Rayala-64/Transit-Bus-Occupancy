"""Static network endpoints: routes with polylines and stops, and the stop lists for the trip picker."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from backend.catalog import RouteCatalog
from backend.db import Database
from backend.deps import get_catalog, get_db
from backend.queries import leg_stop_lists
from backend.schemas import LegStopsOut, RouteOut

router = APIRouter(prefix="/api", tags=["network"])


@router.get("/routes", response_model=list[RouteOut])
def routes(db: Database = Depends(get_db), catalog: RouteCatalog = Depends(get_catalog)):
    """Every route, both directions, with all stops and the road polyline ([lat, lon] pairs)."""
    return catalog.get(db)


@router.get("/stops", response_model=list[LegStopsOut])
def stops(db: Database = Depends(get_db), catalog: RouteCatalog = Depends(get_catalog)):
    """Stops of each leg (route + direction) in driving order, for the From/To picker."""
    return leg_stop_lists(catalog.get(db))
