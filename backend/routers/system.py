"""GET /api/system/metrics: row counts, buses reporting, Spark's Kafka lag per partition and the quarantine count."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from backend import metrics, queries
from backend.db import Database, DatabaseUnavailable
from backend.deps import get_db

router = APIRouter(prefix="/api/system", tags=["system"])


@router.get("/metrics")
def system_metrics(request: Request, db: Database = Depends(get_db)):
    """Never fails because one part is down: each section reports its own status."""
    sources: metrics.MetricsSources = request.app.state.metrics_sources
    try:
        rows = metrics.table_counts(db)
        latest = queries.latest_event_time(db)
        buses = len(queries.fleet_snapshot(db))
        database = {"status": "up", "rows": rows, "latest_event_time": latest, "buses_reporting": buses}
    except DatabaseUnavailable:
        database = {"status": "down", "rows": {}, "latest_event_time": None, "buses_reporting": 0}
    return {"database": database, "kafka": metrics.kafka_lag(sources), "quarantine_count": metrics.quarantine_count(sources.quarantine_dir)}
