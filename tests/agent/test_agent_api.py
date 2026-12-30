"""TC-AG-06 to TC-AG-09: the assistant through its HTTP endpoints, with a scripted model.

The safety rules checked here matter most: nothing is written before a person approves, Reject changes nothing,
a decision can be made only once, and every failure comes back as a clear message.
"""

from __future__ import annotations

import pytest

from tests.agent.fakes import call, say
from tests.agent.test_service import seed_bus

THREAD = "thread-api-001"
PROPOSE = dict(action_type="SHORT_TURN_BUS", route="V-335E", vehicle_id="BMTC_R9_01",
               rationale="Bus BMTC_R9_01 is very crowded and the buses behind it are bunched.")


def chat(client, text="Recommend an action to relieve crowding on V-335E", role="operator", thread=THREAD):
    return client.post("/api/agent/chat", json={"thread_id": thread, "message": text, "role": role})


def approve(client, decision, thread=THREAD):
    return client.post("/api/agent/approve", json={"thread_id": thread, "decision": decision})


def rows(db):
    with db.cursor() as cursor:
        cursor.execute("SELECT status, action_type, route_id, target_vehicle_id, thread_id, sim_time FROM operator_actions ORDER BY action_id")
        return cursor.fetchall()


@pytest.fixture
def busy_route(db, stops):
    seed_bus(db, stops, "BMTC_R9_01", 10, 55, forecast=92.0)


# ---------------------------------------------------------------- setup problems
def test_without_a_key_the_api_starts_and_the_assistant_explains_how_to_fix_it(agent_client):
    client = agent_client(llm=None)  # no model configured
    assert client.get("/api/agent/status").json() == {"available": False, "provider": "google", "model": "gemini-3.5-flash-lite", "max_message_chars": 500}
    response = chat(client)
    assert response.status_code == 503 and "GOOGLE_API_KEY" in response.json()["detail"]
    assert client.get("/api/health").status_code == 200  # the rest of the API is unaffected
    assert approve(client, "approve").status_code == 503


def test_status_never_exposes_the_key(agent_client):
    body = agent_client([say("hi")], google_api_key="secret-key-123").get("/api/agent/status").text
    assert "secret-key-123" not in body


@pytest.mark.parametrize("payload, fragment", [
    ({"thread_id": "short", "message": "hi", "role": "commuter"}, "thread_id"),
    ({"thread_id": "thread with spaces!", "message": "hi", "role": "commuter"}, "thread_id"),
    ({"thread_id": THREAD, "message": "", "role": "commuter"}, "message"),
    ({"thread_id": THREAD, "message": "hi", "role": "admin"}, "role")])
def test_bad_requests_are_422_and_never_reach_the_model(agent_client, payload, fragment):
    client = agent_client([])
    response = client.post("/api/agent/chat", json=payload)
    assert response.status_code == 422 and fragment in response.text and client.llm.calls_made == 0


def test_whitespace_only_and_too_long_messages_are_refused_with_a_reason(agent_client):
    client = agent_client([], max_message_chars=50)
    assert chat(client, "   ").status_code == 422
    long = chat(client, "x" * 60)
    assert long.status_code == 422 and "too long" in long.json()["detail"] and client.llm.calls_made == 0


# ---------------------------------------------------------------- a normal answer
def test_a_chat_answer_has_the_reply_the_specialist_and_the_tool_trace(agent_client, busy_route):
    client = agent_client([call("analyze_occupancy_and_predictions", vehicle_id="BMTC_R9_01"), say("BMTC_R9_01 is 92% full now.")])
    body = chat(client, "How full is BMTC_R9_01?", role="commuter").json()
    assert body["status"] == "DONE" and body["delegated_to"] == "commuter_agent" and body["reply"] == "BMTC_R9_01 is 92% full now."
    assert body["tool_traces"][0]["tool"] == "analyze_occupancy_and_predictions" and body["tool_traces"][0]["output"]["ok"] is True
    assert body["ungrounded_numbers"] == []  # 55 of 60 = 92 %, and the tool returned 92
    assert body["pending_action"] is None


# ---------------------------------------------------------------- DEMO-3: propose, pause, approve
def test_a_proposal_pauses_and_writes_nothing_until_a_person_approves(agent_client, db, busy_route):
    client = agent_client([call("propose_fleet_intervention", **PROPOSE)])
    body = chat(client).json()
    assert body["status"] == "PENDING_APPROVAL" and body["delegated_to"] == "operator_agent"
    assert body["pending_action"]["action_type"] == "SHORT_TURN_BUS" and body["pending_action"]["target_vehicle_id"] == "BMTC_R9_01"
    assert "waiting for your decision" in body["reply"] and body["tool_traces"][0]["tool"] == "propose_fleet_intervention"
    assert rows(db) == [] and client.get("/api/agent/actions").json() == []  # NOTHING executed yet
    assert client.llm.calls_made == 1  # the proposal needs no second model call


def test_approve_writes_exactly_one_row_and_lists_it(agent_client, db, busy_route):
    client = agent_client([call("propose_fleet_intervention", **PROPOSE)])
    pending = chat(client).json()
    assert [event["node"] for event in pending["events"]] == ["coordinator", "operator_agent", "operator_tools", "approval_pending"]
    assert pending["events"][2]["tools"] == ["propose_fleet_intervention"]
    offsets = [event["elapsed_ms"] for event in pending["events"]]
    assert offsets == sorted(offsets)
    assert 0 <= offsets[0] <= offsets[-1] <= pending["duration_ms"]
    result = approve(client, "approve")
    body = result.json()
    assert body["run_id"] == pending["run_id"]
    assert [event["node"] for event in body["events"]] == ["approval_resumed", "await_approval", "execute_fleet_action", "finish"]
    assert body["events"][0]["elapsed_ms"] == 0
    assert body["events"][-1]["elapsed_ms"] <= body["duration_ms"]
    assert result.status_code == 200 and body["decision"] == "APPROVED" and body["status"] == "DONE" and "simulated" in body["reply"]
    stored = rows(db)
    assert len(stored) == 1 and stored[0][:5] == ("APPROVED", "SHORT_TURN_BUS", "1097", "BMTC_R9_01", THREAD) and stored[0][5] is not None
    listed = client.get("/api/agent/actions").json()
    assert [(a["status"], a["route_name"], a["target_vehicle_id"]) for a in listed] == [("APPROVED", "V-335E", "BMTC_R9_01")]
    assert listed[0]["action_id"] == body["action_id"]


def test_reject_records_the_refusal_and_changes_nothing_else(agent_client, db, busy_route):
    client = agent_client([call("propose_fleet_intervention", **PROPOSE)])
    chat(client)
    body = approve(client, "reject").json()
    assert body["decision"] == "REJECTED" and "Nothing was changed" in body["reply"]
    assert [r[0] for r in rows(db)] == ["REJECTED"]  # never an APPROVED row
    with db.cursor() as cursor:
        cursor.execute("SELECT (SELECT count(*) FROM vehicle_telemetry), (SELECT count(*) FROM occupancy_state), (SELECT count(*) FROM alerts)")
        assert cursor.fetchone() == (1, 1, 0)  # the pipeline's tables are untouched


def test_a_decision_can_be_made_only_once(agent_client, db, busy_route):
    client = agent_client([call("propose_fleet_intervention", **PROPOSE)])
    chat(client)
    assert approve(client, "approve").status_code == 200
    again = approve(client, "approve")
    assert again.status_code == 409 and "Nothing is waiting" in again.json()["detail"]
    assert len(rows(db)) == 1  # the double click did not write a second row


def test_approving_with_nothing_pending_or_for_an_unknown_thread_is_409(agent_client, db):
    client = agent_client([say("hello")])
    assert approve(client, "approve", thread="thread-never-1").status_code == 409
    chat(client, "hi", role="commuter")
    assert approve(client, "approve").status_code == 409  # answered, nothing proposed
    assert rows(db) == []


def test_another_conversation_cannot_approve_this_ones_action(agent_client, db, busy_route):
    client = agent_client([call("propose_fleet_intervention", **PROPOSE)])
    chat(client)
    assert approve(client, "approve", thread="thread-other-1").status_code == 409
    assert rows(db) == []
    assert approve(client, "approve").status_code == 200  # the right thread still can


def test_the_assistant_cannot_be_asked_something_else_while_an_action_is_waiting(agent_client, busy_route):
    client = agent_client([call("propose_fleet_intervention", **PROPOSE)])
    chat(client)
    blocked = chat(client, "and what about route 500-D?")
    assert blocked.status_code == 409 and "Approve or reject" in blocked.json()["detail"] and client.llm.calls_made == 1


def test_after_the_decision_the_conversation_continues_and_remembers(agent_client, busy_route):
    client = agent_client([call("propose_fleet_intervention", **PROPOSE), say("Anything else?")])
    chat(client)
    approve(client, "approve")
    follow = chat(client, "thanks, anything else I should check?")
    assert follow.status_code == 200 and follow.json()["reply"] == "Anything else?" and follow.json()["tool_traces"] == []
    shown = [type(m).__name__ for m in client.llm.seen[-1]]
    assert shown.count("HumanMessage") == 2  # the earlier request is still in the conversation


def test_an_invalid_proposal_does_not_pause_and_the_model_gets_the_reason(agent_client, db, busy_route):
    bad = dict(PROPOSE, vehicle_id="BMTC_R9_55")  # no such bus is running
    client = agent_client([call("propose_fleet_intervention", **bad), say("That bus is not running, so I cannot propose that.")])
    body = chat(client).json()
    assert body["status"] == "DONE" and body["pending_action"] is None and "not running" in body["reply"]
    assert "not currently running" in body["tool_traces"][0]["output"]["message"] and rows(db) == []


def test_the_commuter_specialist_cannot_propose_actions(agent_client, db, busy_route):
    client = agent_client([call("propose_fleet_intervention", **PROPOSE), say("I cannot do that.")])
    body = chat(client, role="commuter").json()
    assert body["status"] == "DONE" and body["pending_action"] is None and rows(db) == []  # the tool does not exist for this specialist


def test_a_database_failure_while_recording_is_reported_and_the_retry_finishes_the_job(agent_client, db, busy_route, monkeypatch):
    from backend.agent import service
    from backend.db import DatabaseUnavailable

    client = agent_client([call("propose_fleet_intervention", **PROPOSE)])
    chat(client)
    real = service.record_decision
    monkeypatch.setattr(service, "record_decision", lambda *a, **k: (_ for _ in ()).throw(DatabaseUnavailable("down")))
    failed = approve(client, "approve")
    assert failed.status_code == 503 and rows(db) == []
    monkeypatch.setattr(service, "record_decision", real)
    retried = approve(client, "approve")
    assert retried.status_code == 200 and [r[0] for r in rows(db)] == ["APPROVED"]  # recorded once, after the retry


def test_after_an_api_restart_a_pending_proposal_is_gone_and_says_so(agent_client, db, busy_route):
    first = agent_client([call("propose_fleet_intervention", **PROPOSE)])
    chat(first)
    second = agent_client([])  # a new API process: conversations live in memory, so the proposal is lost
    response = approve(second, "approve")
    assert response.status_code == 409 and "restarted" in response.json()["detail"] and rows(db) == []


# ---------------------------------------------------------------- model failures and limits
def test_a_busy_model_gives_429_with_advice_and_does_not_leak_details(agent_client, monkeypatch):
    monkeypatch.setattr("backend.agent.graph.RETRY_WAIT_SEC", 0)
    client = agent_client([RuntimeError("429 RESOURCE_EXHAUSTED key=AIza-SECRET"), RuntimeError("429 RESOURCE_EXHAUSTED key=AIza-SECRET")])
    response = chat(client, "hi", role="commuter")
    assert response.status_code == 429 and "quota is busy" in response.json()["detail"] and "AIza-SECRET" not in response.text


def test_a_rejected_key_and_a_generic_failure_have_their_own_messages(agent_client):
    rejected = chat(agent_client([RuntimeError("403 API key not valid")]), "hi", role="commuter")
    assert rejected.status_code == 503 and "GOOGLE_API_KEY" in rejected.json()["detail"]
    broken = chat(agent_client([RuntimeError("connection reset by peer")]), "hi", role="commuter", thread="thread-api-002")
    assert broken.status_code == 502 and "failed to answer" in broken.json()["detail"] and "connection reset" not in broken.text


def test_a_looping_model_is_stopped_with_a_clear_message(agent_client):
    client = agent_client([call("get_route_corridor_info", route="V-335E") for _ in range(30)], recursion_limit=6)
    response = chat(client, "loop", role="commuter")
    assert response.status_code == 502 and "round in circles" in response.json()["detail"]


def test_the_per_conversation_rate_limit_protects_the_free_quota(agent_client):
    client = agent_client([say("1"), say("2"), say("3")], rate_limit_per_minute=2)
    assert chat(client, "a", role="commuter").status_code == 200
    assert chat(client, "b", role="commuter").status_code == 200
    limited = chat(client, "c", role="commuter")
    assert limited.status_code == 429 and "Too many questions" in limited.json()["detail"] and client.llm.calls_made == 2
    assert chat(client, "d", role="commuter", thread="thread-api-009").status_code == 200  # another conversation is not affected


def test_the_audit_list_validates_its_limit(agent_client):
    client = agent_client([])
    assert client.get("/api/agent/actions", params={"limit": 0}).status_code == 422
    assert client.get("/api/agent/actions", params={"limit": 101}).status_code == 422
    assert client.get("/api/agent/actions").json() == []
