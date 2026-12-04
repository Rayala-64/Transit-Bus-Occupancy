"""GET /api/pipeline/topics: Kafka topics, partitions and offsets for the Pipeline monitor page (read-only)."""

from __future__ import annotations

from fastapi import APIRouter, Request

from backend import pipeline
from backend.metrics import MetricsSources

router = APIRouter(prefix="/api/pipeline", tags=["pipeline"])


@router.get("/topics")
def topics(request: Request):
    """Never fails: when the broker is down the answer has status "unavailable" and no topics."""
    sources: MetricsSources = request.app.state.metrics_sources
    return pipeline.pipeline_topics(sources)
