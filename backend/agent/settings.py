"""Settings of the AI assistant. The API key comes only from the environment or the gitignored .env, never from code."""

from __future__ import annotations

from collections.abc import Mapping

from pydantic import BaseModel, ConfigDict, Field, SecretStr

from simulator.models.pipeline_config import effective_environment


class AgentSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    llm_provider: str = "google"
    # Stable Gemini Flash model. Check what your key can use with:  python -m backend.agent.list_models
    llm_model: str = "gemini-3.1-flash-lite"
    google_api_key: SecretStr | None = None
    temperature: float = Field(default=0.0, ge=0, le=1)  # 0: the same question gives the same tool calls
    max_message_chars: int = Field(default=500, ge=20, le=4000)
    rate_limit_per_minute: int = Field(default=10, ge=1, le=120)  # per thread; protects the free quota
    recursion_limit: int = Field(default=10, ge=4, le=40)  # a confused model cannot loop forever
    bunching_headway_sec: int = Field(default=180, ge=1)  # buses closer than this are "bunched" (Phase 5 PRD 4.3)
    gap_headway_sec: int = Field(default=900, ge=1)  # a gap longer than this is a service gap

    @property
    def configured(self) -> bool:
        return self.google_api_key is not None and bool(self.google_api_key.get_secret_value().strip())


def load_agent_settings(environ: Mapping[str, str] | None = None) -> AgentSettings:
    """LLM_PROVIDER, LLM_MODEL, GOOGLE_API_KEY, AGENT_RATE_LIMIT_PER_MINUTE from the environment/.env."""
    env = effective_environment(environ)
    values: dict = {}
    if env.get("LLM_PROVIDER", "").strip():
        values["llm_provider"] = env["LLM_PROVIDER"].strip().lower()
    if env.get("LLM_MODEL", "").strip():
        values["llm_model"] = env["LLM_MODEL"].strip()
    if env.get("GOOGLE_API_KEY", "").strip():
        values["google_api_key"] = env["GOOGLE_API_KEY"].strip()
    if env.get("AGENT_RATE_LIMIT_PER_MINUTE", "").strip():
        values["rate_limit_per_minute"] = int(env["AGENT_RATE_LIMIT_PER_MINUTE"])
    return AgentSettings(**values)
