"""The three demo scenarios against the REAL Gemini model and the REAL running pipeline. Skipped without GOOGLE_API_KEY.

Run by hand when the simulator + Spark are running and the API is NOT needed (this builds its own app):
    .venv\\Scripts\\python -m pytest -q -m llm -s tests/agent/test_live_gemini.py

Free-tier quotas allow only a few requests a minute, so the tests pause between scenarios. They write nothing to the
database: the DEMO-3 proposal is left waiting (in memory) and never approved.
A real model can word things differently each time, so these tests check WHICH tools were used and that the figures are
grounded, not the exact text. Results are printed so they can be copied into the status file honestly.
"""

from __future__ import annotations

import time

import psycopg2
import pytest
from fastapi.testclient import TestClient

from backend.agent.settings import load_agent_settings
from backend.main import create_app
from backend.settings import load_api_settings

pytestmark = pytest.mark.llm
PAUSE_SEC = 20  # stay under the free tier's requests-per-minute limit


@pytest.fixture(scope="module")
def client():
    settings = load_api_settings()
    if not load_agent_settings().configured:
        pytest.skip("GOOGLE_API_KEY is not set in .env")
    try:
        app = create_app(settings)
        with TestClient(app) as test_client:
            if test_client.get("/api/health").json()["db"] != "up":
                pytest.skip("TimescaleDB is not running")
            if not test_client.get("/api/fleet/live").json():
                pytest.skip("no buses in the database: start the simulator and the Spark job first")
            yield test_client
    except psycopg2.OperationalError as error:
        pytest.skip(f"no database: {error}")


def ask(client, text, role, thread):
    time.sleep(PAUSE_SEC)
    response = client.post("/api/agent/chat", json={"thread_id": thread, "message": text, "role": role})
    assert response.status_code == 200, response.text
    body = response.json()
    print(f"\n[{role}] {text}\n  -> {body['status']} via {body['delegated_to']}; tools: {[t['tool'] for t in body['tool_traces']]}\n  reply: {body['reply']}\n  ungrounded: {body['ungrounded_numbers']}")
    return body


def test_demo_1_commuter_compares_the_next_buses(client):
    body = ask(client, "I am waiting at Domlur on V-335E. Should I take the next bus or wait for the following one?", "commuter", "live-demo-1")
    assert body["delegated_to"] == "commuter_agent" and body["status"] == "DONE"
    assert "compare_upcoming_buses_at_stop" in [t["tool"] for t in body["tool_traces"]]
    assert body["ungrounded_numbers"] == []


def test_demo_2_operator_explains_crowding_with_data(client):
    body = ask(client, "Why is route V-335E crowded right now?", "operator", "live-demo-2")
    assert body["delegated_to"] == "operator_agent" and body["status"] == "DONE"
    used = {t["tool"] for t in body["tool_traces"]}
    assert used & {"get_active_operational_alerts", "analyze_occupancy_and_predictions", "analyze_headway_and_delays"}
    assert body["ungrounded_numbers"] == []


def test_demo_3_operator_action_waits_for_a_human(client):
    """Only meaningful while something is crowded: with every bus LOW the assistant correctly declines to propose an action."""
    fleet = [b for b in client.get("/api/fleet/live").json() if b["route_id"] == "1097"]
    if not any(b["crowding_level"] == "HIGH" or b["predicted_crowding_level"] == "HIGH" for b in fleet):
        pytest.skip("no V-335E bus is very crowded or forecast to be right now: run the live pipeline (simulator + Spark) for a few minutes first")
    before = client.get("/api/agent/actions").json()
    body = ask(client, "Recommend and execute an intervention to relieve crowding on route V-335E.", "operator", "live-demo-3")
    assert body["status"] == "PENDING_APPROVAL" and body["pending_action"] is not None
    assert client.get("/api/agent/actions").json() == before  # proposing wrote nothing
