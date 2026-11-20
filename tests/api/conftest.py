"""Set-up for the API tests.

They use the same throw-away database schema as tests/db (so the real tables are never touched) and are SKIPPED,
not passed, when TimescaleDB is not running.
"""

from __future__ import annotations

import psycopg2
import pytest
from fastapi.testclient import TestClient

from backend.agent.settings import AgentSettings
from backend.db import Database
from backend.main import create_app
from backend.metrics import MetricsSources
from backend.settings import load_api_settings
from db.db_writer import connect
from simulator.models.pipeline_config import load_pipeline_config
from db.gtfs_reference import DEFAULT_PROCESSED_DIR, PROCESSED_DIR_CHECK, load_gtfs
from tests.db.conftest import T0, db, db_connection  # noqa: F401  (fixtures re-used from tests/db)


def pytest_collection_modifyitems(items):
    for item in items:
        if "tests/api/" in item.nodeid.replace("\\", "/"):
            item.add_marker(pytest.mark.api)


class OneConnection:
    """Stands in for the connection pool: every request uses the test's own connection (which sees the scratch schema)."""

    def __init__(self, conn) -> None:
        self._conn = conn

    def getconn(self):
        return self._conn

    def putconn(self, conn, close: bool = False) -> None:
        pass

    def closeall(self) -> None:
        pass


class DownSource:
    """A pool whose database is unreachable."""

    def getconn(self):
        raise psycopg2.OperationalError("connection refused (test)")

    def putconn(self, conn, close: bool = False) -> None:
        pass

    def closeall(self) -> None:
        pass


@pytest.fixture
def api_connection(db):  # noqa: F811
    """The API's own connection to the scratch schema (separate from the test's, as in real life: the API and Spark
    never share a connection). The test's writes are committed, so the API sees them."""
    with db.cursor() as cursor:
        cursor.execute("SELECT current_schema()")
        schema = cursor.fetchone()[0]
    settings = load_pipeline_config("config/pipeline_config.yaml")
    conn = connect(settings.database)
    with conn.cursor() as cursor:
        cursor.execute(f"SET search_path TO {schema}, public")
    conn.commit()
    yield conn
    conn.close()  # before the schema is dropped


@pytest.fixture
def client_factory(api_connection, tmp_path):
    """Builds a TestClient on top of the scratch schema; closes it (and the app's lifespan) afterwards.
    The live poller runs 10x a second so WebSocket tests stay fast. Spark's checkpoint and quarantine folders are
    empty temporary ones and the Kafka address is a dead port, so no test depends on the real pipeline."""
    clients: list[TestClient] = []
    settings = load_api_settings()
    settings = settings.model_copy(update={"live_poll_seconds": 0.1, "status_every_seconds": 0.6, "agent": AgentSettings()})  # never a real key in tests
    default_sources = MetricsSources(tmp_path / "checkpoints", tmp_path / "quarantine", "localhost:1", kafka_timeout_sec=0.5)

    def make(source=None, metrics_sources: MetricsSources | None = None) -> TestClient:
        app = create_app(settings, Database(source or OneConnection(api_connection)), metrics_sources or default_sources)
        client = TestClient(app)
        client.__enter__()
        clients.append(client)
        return client

    yield make
    for client in clients:
        client.__exit__(None, None, None)


@pytest.fixture
def gtfs_loaded(db):  # noqa: F811
    if not PROCESSED_DIR_CHECK.exists():
        pytest.skip("processed GTFS not built")
    load_gtfs(db, DEFAULT_PROCESSED_DIR)


@pytest.fixture
def client(client_factory, gtfs_loaded):
    return client_factory()
