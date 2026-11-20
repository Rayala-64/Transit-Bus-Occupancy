"""Health check: always answers, and says whether the database is reachable."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from backend.db import Database, DatabaseUnavailable
from backend.deps import get_db
from backend.queries import latest_event_time
from backend.schemas import HealthOut

router = APIRouter(prefix="/api", tags=["system"])


@router.get("/health", response_model=HealthOut)
def health(db: Database = Depends(get_db)):
    """Never 503: reports whether the database is reachable and when the newest bus event happened (simulator clock)."""
    try:
        return HealthOut(status="ok", db="up", latest_event_time=latest_event_time(db))
    except DatabaseUnavailable:
        return HealthOut(status="degraded", db="down", latest_event_time=None)
