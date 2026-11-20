"""API settings. The database comes from config/pipeline_config.yaml and .env (same as Spark); the API adds a few knobs."""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from backend.agent.settings import AgentSettings, load_agent_settings
from simulator.models.pipeline_config import PipelineSettings, effective_environment, load_pipeline_config

DEFAULT_PIPELINE_CONFIG = Path(__file__).resolve().parent.parent / "config" / "pipeline_config.yaml"


class ApiSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    pipeline: PipelineSettings
    cors_origins: list[str] = Field(default=["http://localhost:3000", "http://127.0.0.1:3000"])
    live_poll_seconds: float = Field(default=1.0, gt=0.05, le=30)
    status_every_seconds: float = Field(default=5.0, gt=0.5, le=60)
    pool_max_connections: int = Field(default=4, ge=1, le=20)
    agent: AgentSettings = Field(default_factory=AgentSettings)


def load_api_settings(config_path: str | Path = DEFAULT_PIPELINE_CONFIG, environ: dict[str, str] | None = None) -> ApiSettings:
    """Pipeline settings, plus API_CORS_ORIGINS (comma separated), LIVE_POLL_SECONDS and API_POOL_SIZE from the environment/.env."""
    env = effective_environment(environ)
    extra: dict = {}
    if env.get("API_CORS_ORIGINS", "").strip():
        extra["cors_origins"] = [origin.strip() for origin in env["API_CORS_ORIGINS"].split(",") if origin.strip()]
    if env.get("LIVE_POLL_SECONDS", "").strip():
        extra["live_poll_seconds"] = float(env["LIVE_POLL_SECONDS"])
    if env.get("API_POOL_SIZE", "").strip():
        extra["pool_max_connections"] = int(env["API_POOL_SIZE"])
    return ApiSettings(pipeline=load_pipeline_config(config_path, environ), agent=load_agent_settings(environ), **extra)
