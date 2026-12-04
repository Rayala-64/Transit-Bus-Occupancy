"""The FastAPI app.   Run:  .venv\\Scripts\\python -m uvicorn backend.main:app --port 8000

The dashboard talks only to this app; it never reaches Kafka or the database directly (Phase 4 PRD section 1).
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from backend.agent.llm import AgentError, AgentNotConfigured, build_llm
from backend.agent.runtime import AgentRuntime
from backend.catalog import RouteCatalog
from backend.db import Database, DatabaseUnavailable
from backend.live import LivePoller
from backend.metrics import PROJECT_ROOT, MetricsSources
from backend.routers import agent, health, live_state, pipeline, routes, system, ws
from backend.settings import ApiSettings, load_api_settings
from simulator.models.kafka_config import load_kafka_config

logger = logging.getLogger(__name__)


def default_metrics_sources(settings: ApiSettings) -> MetricsSources:
    spark = settings.pipeline.spark
    return MetricsSources(
        checkpoint_dir=PROJECT_ROOT / spark.checkpoint_dir, quarantine_dir=PROJECT_ROOT / spark.quarantine_dir,
        bootstrap_servers=load_kafka_config(PROJECT_ROOT / "config" / "kafka_config.yaml").bootstrap_servers)


def create_app(settings: ApiSettings | None = None, database: Database | None = None,
               metrics_sources: MetricsSources | None = None, llm: Any | None = None) -> FastAPI:
    """Build the app. Tests pass their own `database` (pointing at a throw-away schema), metrics folders and a scripted `llm`."""
    api_settings = settings or load_api_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.settings = api_settings
        app.state.db = database or Database.from_settings(api_settings)
        app.state.catalog = RouteCatalog()
        app.state.agent = AgentRuntime(app.state.db, lambda: app.state.catalog.get(app.state.db), api_settings.agent, llm or _llm_or_none(api_settings))
        app.state.metrics_sources = metrics_sources or default_metrics_sources(api_settings)
        app.state.live = LivePoller(app.state.db, api_settings.live_poll_seconds, api_settings.status_every_seconds)
        poller_task = asyncio.create_task(app.state.live.run())
        yield
        poller_task.cancel()
        with suppress(asyncio.CancelledError):
            await poller_task
        app.state.db.close()

    app = FastAPI(title="BMTC Transit Intelligence API", version="1.0", lifespan=lifespan)
    app.add_middleware(CORSMiddleware, allow_origins=api_settings.cors_origins, allow_methods=["GET", "POST"], allow_headers=["*"])

    @app.exception_handler(DatabaseUnavailable)
    async def database_down(_: Request, error: DatabaseUnavailable):
        logger.warning("database unavailable: %s", error)
        return JSONResponse(status_code=503, content={"detail": "database unavailable"})

    @app.exception_handler(AgentError)
    async def agent_problem(_: Request, error: AgentError):
        return JSONResponse(status_code=error.status_code, content={"detail": str(error)})

    @app.exception_handler(LookupError)
    async def missing_data(_: Request, error: LookupError):
        return JSONResponse(status_code=503, content={"detail": str(error)})

    for module in (health, system, routes, live_state, ws, agent, pipeline):
        app.include_router(module.router)
    return app


def _llm_or_none(settings: ApiSettings) -> Any | None:
    """The language model, or None when no key is configured (the API still starts; the assistant answers 503 with how to fix it)."""
    try:
        return build_llm(settings.agent)
    except AgentNotConfigured as error:
        logger.info("AI assistant disabled: %s", error)
        return None


def app_factory() -> FastAPI:
    """For uvicorn:  python -m uvicorn backend.main:app_factory --factory --port 8000"""
    return create_app()
