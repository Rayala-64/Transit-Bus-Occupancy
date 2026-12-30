"""Set-up for the assistant tests. They reuse the API tests' throw-away database schema and seed builders, and are
SKIPPED (not passed) when TimescaleDB is not running. No test here calls a real language model."""

from __future__ import annotations

import pytest

from backend.db import Database
from backend.queries import load_route_catalog
from tests.api.conftest import OneConnection, api_connection, gtfs_loaded  # noqa: F401  (fixtures re-used)
from tests.api.seed import leg_stop_ids
from tests.db.conftest import db, db_connection  # noqa: F401


def pytest_collection_modifyitems(items):
    for item in items:
        if "tests/agent/" in item.nodeid.replace("\\", "/") and not item.get_closest_marker("evaluation") and not item.get_closest_marker("llm"):
            item.add_marker(pytest.mark.agent)


@pytest.fixture
def database(api_connection, gtfs_loaded):  # noqa: F811
    """What the tools use: the API's own connection to the scratch schema, with the GTFS reference loaded."""
    return Database(OneConnection(api_connection))


@pytest.fixture
def catalog(database):
    return load_route_catalog(database)


@pytest.fixture
def stops(db, gtfs_loaded):  # noqa: F811
    """Stop ids of V-335E towards Kadugodi (46 stops)."""
    return leg_stop_ids(db)


@pytest.fixture
def agent_client(api_connection, gtfs_loaded, tmp_path):  # noqa: F811
    """Builds the real API on the scratch schema with a scripted model. `make(script, **agent_settings)` -> TestClient."""
    from fastapi.testclient import TestClient

    from backend.agent.settings import AgentSettings
    from backend.main import create_app
    from backend.metrics import MetricsSources
    from backend.settings import load_api_settings
    from tests.agent.fakes import ScriptedChat

    clients = []

    def make(script=None, *, llm=..., **agent_settings):
        settings = load_api_settings().model_copy(update={"live_poll_seconds": 30, "agent": AgentSettings(**agent_settings)})
        model = ScriptedChat(script or []) if llm is ... else llm
        app = create_app(settings, Database(OneConnection(api_connection)), MetricsSources(tmp_path / "c", tmp_path / "q", "localhost:1", 0.5), model)
        client = TestClient(app)
        client.__enter__()
        client.llm = model
        clients.append(client)
        return client

    yield make
    for client in clients:
        client.__exit__(None, None, None)
