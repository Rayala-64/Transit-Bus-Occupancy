"""Validated Phase 3 settings, loaded from config/pipeline_config.yaml.

Same style as the Kafka config: strict, so a typo is an error. The database password is
never stored in YAML or code. It is read from the POSTGRES_PASSWORD environment variable,
or from a gitignored .env file in the project root.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path

import yaml
from pydantic import Field, PositiveInt

from simulator.models.config import StrictModel

PASSWORD_ENV_VAR = "POSTGRES_PASSWORD"
# environment variable -> DatabaseSettings field it replaces
DATABASE_ENV_OVERRIDES = {
    "POSTGRES_HOST": "host",
    "POSTGRES_PORT": "port",
    "POSTGRES_DB": "name",
    "POSTGRES_USER": "user",
}
DEFAULT_ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


class MissingPasswordError(RuntimeError):
    """The database password was not provided."""


class DatabaseSettings(StrictModel):
    host: str
    port: PositiveInt
    name: str
    user: str
    connect_timeout_sec: PositiveInt
    insert_page_size: PositiveInt = Field(le=10_000)

    def connection_kwargs(self, password: str) -> dict[str, str | int]:
        """Arguments for psycopg2.connect()."""
        return {
            "host": self.host,
            "port": self.port,
            "dbname": self.name,
            "user": self.user,
            "password": password,
            "connect_timeout": self.connect_timeout_sec,
        }


class PipelineSettings(StrictModel):
    database: DatabaseSettings


def read_env_file(path: str | Path) -> dict[str, str]:
    """Parse simple KEY=VALUE lines. Blank lines and # comments are ignored. A missing file gives {}."""
    file = Path(path)
    if not file.exists():
        return {}
    values: dict[str, str] = {}
    for line in file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip().strip("'\"")
    return values


def effective_environment(
    environ: Mapping[str, str] | None = None, env_file: str | Path = DEFAULT_ENV_FILE
) -> dict[str, str]:
    """The .env file values, overridden by real environment variables."""
    return {**read_env_file(env_file), **dict(os.environ if environ is None else environ)}


def load_pipeline_config(
    path: str | Path, environ: Mapping[str, str] | None = None, env_file: str | Path = DEFAULT_ENV_FILE
) -> PipelineSettings:
    """Load the YAML, then apply POSTGRES_HOST / PORT / DB / USER from the environment or .env."""
    with Path(path).open(encoding="utf-8") as handle:
        raw = yaml.safe_load(handle)
    env = effective_environment(environ, env_file)
    database = dict(raw.get("database", {}))
    for variable, field in DATABASE_ENV_OVERRIDES.items():
        if env.get(variable, "").strip():
            database[field] = env[variable].strip()
    return PipelineSettings.model_validate({**raw, "database": database})


def database_password(environ: Mapping[str, str] | None = None, env_file: str | Path = DEFAULT_ENV_FILE) -> str:
    password = effective_environment(environ, env_file).get(PASSWORD_ENV_VAR, "")
    if not password:
        raise MissingPasswordError(
            f"{PASSWORD_ENV_VAR} is not set. Copy .env.example to .env and choose a password, "
            "or set the environment variable."
        )
    return password
