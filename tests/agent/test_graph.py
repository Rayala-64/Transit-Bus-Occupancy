"""TC-AG-02 to TC-AG-05: routing, tool use, memory, grounding and limits, with a scripted model (no key, no cost)."""

from __future__ import annotations

import pytest
from langchain_core.messages import HumanMessage, ToolMessage

from backend.agent.graph import build_graph, text_of
from backend.agent.llm import AgentBusy
from backend.agent.prompts import classify_role
from backend.agent.settings import AgentSettings
from tests.agent.fakes import ScriptedChat, call, calls, say
from tests.agent.test_service import seed_bus

CFG = {"configurable": {"thread_id": "thread-test-1"}, "recursion_limit": 12}


def run(graph, text, role="auto", thread="thread-test-1"):
    config = {**CFG, "configurable": {"thread_id": thread}}
    graph.invoke({"messages": [HumanMessage(content=text)], "role": role}, config)
    return graph.get_state(config).values


def make(database, catalog, script, **settings):
    llm = ScriptedChat(script)
    return llm, build_graph(database, catalog, AgentSettings(**settings), llm)


def stop20(catalog):
    return next(r for r in catalog if r.route_id == "1097").directions[0].stops[19].name


# ---------------------------------------------------------------- routing (no model call)
@pytest.mark.parametrize("text, role", [
    ("Why is route V-335E crowded right now?", "operator"), ("Any overcrowding alerts?", "operator"),
    ("Show headway gaps and bunching", "operator"), ("Dispatch a reserve bus", "operator"),
    ("Should I take the next bus or wait?", "commuter"), ("How full is the bus at Domlur?", "commuter")])
def test_auto_role_is_decided_by_keywords(text, role):
    assert classify_role(text) == role


def test_the_toggle_decides_the_specialist_and_each_sees_only_its_own_tools(database, catalog):
    llm, graph = make(database, catalog, [say("Hello commuter."), say("Hello operator.")])
    commuter = run(graph, "Why is route V-335E crowded?", role="commuter", thread="thread-c-1")  # toggle wins over keywords
    operator = run(graph, "Should I wait?", role="operator", thread="thread-o-1")
    assert commuter["delegated_to"] == "commuter_agent" and operator["delegated_to"] == "operator_agent"
    assert "propose_fleet_intervention" in llm.bound_tools  # bound for the operator worker only (checked below)


def test_the_commuter_worker_is_never_offered_alerts_or_the_proposal_tool(database, catalog):
    from backend.agent.tools import make_tools

    tools = make_tools(database, catalog, AgentSettings())
    assert [t.name for t in tools["commuter"]] == ["get_route_corridor_info", "compare_upcoming_buses_at_stop", "analyze_occupancy_and_predictions", "analyze_headway_and_delays"]
    assert {"get_active_operational_alerts", "propose_fleet_intervention"} <= {t.name for t in tools["operator"]}


# ---------------------------------------------------------------- DEMO-1 style: commuter, tools, grounded answer
def test_commuter_question_calls_the_tool_then_answers_with_numbers_from_the_tool(database, catalog, db, stops):
    seed_bus(db, stops, "BMTC_R9_01", 18, 53, forecast=91.0)
    seed_bus(db, stops, "BMTC_R9_02", 10, 20, forecast=33.0)
    stop = stop20(catalog)
    llm, graph = make(database, catalog, [
        call("compare_upcoming_buses_at_stop", route="V-335E", stop=stop),
        say("BMTC_R9_01 is 88% full now and forecast at 91%, but BMTC_R9_02 is forecast at 33%. Wait for BMTC_R9_02.")])
    state = run(graph, f"I am at {stop} on V-335E. Take the next bus or wait?", role="commuter")
    assert llm.calls_made == 2  # one to choose the tool, one to answer: the cost of a question
    assert [t["tool"] for t in state["tool_traces"]] == ["compare_upcoming_buses_at_stop"]
    trace = state["tool_traces"][0]["output"]
    assert trace["ok"] and trace["directions"][0]["least_crowded"]["vehicle_id"] == "BMTC_R9_02"
    assert state["ungrounded_numbers"] == []  # 88, 91 and 33 all came from the tool
    assert "BMTC_R9_02" in text_of(state["messages"][-1].content)


@pytest.mark.parametrize("wait,flagged", [(6, []), (10, ["10 minutes"])])
def test_wait_must_match_eta_even_when_the_delay_matches(database, catalog, db, stops, wait, flagged):
    from tests.agent.evaluation.fixtures import seed_snapshot

    seed_snapshot(db, stops, "eta")
    _, graph = make(database, catalog, [
        call("compare_upcoming_buses_at_stop", route="V-335E", stop=stop20(catalog)),
        say(f"BMTC_R9_01 boards in about {wait} minutes. It is 10 min late.")])
    state = run(graph, "When can I board at Helicopter Division on V-335E?", role="commuter")
    assert state["tool_traces"][0]["output"]["directions"][0]["buses"][0]["eta_minutes"] == 6
    assert state["ungrounded_numbers"] == flagged


def test_a_number_the_model_made_up_is_flagged(database, catalog, db, stops):
    seed_bus(db, stops, "BMTC_R9_01", 18, 53, forecast=91.0)
    _, graph = make(database, catalog, [
        call("analyze_occupancy_and_predictions", vehicle_id="BMTC_R9_01"),
        say("The bus is 88% full, so about 95% by the next stop, in 7 minutes.")])  # 95% and 7 minutes were not returned
    state = run(graph, "How full is BMTC_R9_01?", role="commuter")
    assert state["ungrounded_numbers"] == ["95%", "7 minutes"]


def test_numbers_the_user_typed_are_not_flagged(database, catalog):
    _, graph = make(database, catalog, [say("Yes, 85% means very crowded.")])
    assert run(graph, "Is 85% a lot?", role="commuter")["ungrounded_numbers"] == []


def test_two_tools_can_be_called_in_one_step(database, catalog, db, stops):
    seed_bus(db, stops, "BMTC_R9_01", 10, 55, forecast=92.0)
    _, graph = make(database, catalog, [
        calls(("analyze_occupancy_and_predictions", {"route": "V-335E"}), ("analyze_headway_and_delays", {"route": "V-335E"})),
        say("One bus is very crowded.")])
    state = run(graph, "Why is V-335E crowded?", role="operator")
    assert [t["tool"] for t in state["tool_traces"]] == ["analyze_occupancy_and_predictions", "analyze_headway_and_delays"]


def test_tool_traces_are_this_turns_only(database, catalog):
    _, graph = make(database, catalog, [call("get_route_corridor_info", route="V-335E"), say("Two directions."), say("Sure.")])
    first = run(graph, "Tell me about V-335E", role="commuter")
    second = run(graph, "Thanks", role="commuter")
    assert len(first["tool_traces"]) == 1 and second["tool_traces"] == []


# ---------------------------------------------------------------- memory (TC-A03)
def test_a_follow_up_in_the_same_thread_sees_the_earlier_conversation(database, catalog, db, stops):
    seed_bus(db, stops, "BMTC_R9_01", 9, 30, forecast=62.0)
    llm, graph = make(database, catalog, [
        call("analyze_occupancy_and_predictions", vehicle_id="BMTC_R9_01"), say("BMTC_R9_01 is at 50%."),
        call("analyze_occupancy_and_predictions", vehicle_id="BMTC_R9_01"), say("Its forecast is 62%.")])
    run(graph, "Check bus BMTC_R9_01", role="commuter", thread="thread-m-1")
    run(graph, "What is its forecast at the next stop?", role="commuter", thread="thread-m-1")
    shown = [text_of(m.content) for m in llm.seen[2] if isinstance(m, HumanMessage)]
    assert shown == ["Check bus BMTC_R9_01", "What is its forecast at the next stop?"]  # the model saw the first question too


def test_other_threads_do_not_see_each_others_conversations(database, catalog):
    llm, graph = make(database, catalog, [say("a"), say("b")])
    run(graph, "secret question", role="commuter", thread="thread-x-1")
    run(graph, "another", role="commuter", thread="thread-y-1")
    assert [text_of(m.content) for m in llm.seen[1] if isinstance(m, HumanMessage)] == ["another"]


# ---------------------------------------------------------------- failures and limits
def test_a_model_that_loops_on_tools_is_stopped_by_the_recursion_limit(database, catalog):
    from langgraph.errors import GraphRecursionError

    _, graph = make(database, catalog, [call("get_route_corridor_info", route="V-335E") for _ in range(30)])
    with pytest.raises(GraphRecursionError):
        run(graph, "loop", role="commuter")


def test_a_bad_tool_name_or_argument_comes_back_as_an_error_message_the_model_can_read(database, catalog):
    llm, graph = make(database, catalog, [call("delete_all_buses"), say("Sorry, I cannot do that.")])
    state = run(graph, "do something odd", role="commuter")
    tool_message = next(m for m in state["messages"] if isinstance(m, ToolMessage))
    assert "not a valid tool" in text_of(tool_message.content).lower() or "error" in text_of(tool_message.content).lower()
    assert state["messages"][-1].content == "Sorry, I cannot do that."


def test_missing_arguments_do_not_crash_the_graph(database, catalog):
    _, graph = make(database, catalog, [call("compare_upcoming_buses_at_stop", route="V-335E"), say("Which stop?")])
    state = run(graph, "next bus?", role="commuter")
    assert "Which stop?" == text_of(state["messages"][-1].content)


def test_a_busy_model_is_retried_once_then_the_friendly_error_is_raised(database, catalog, monkeypatch):
    monkeypatch.setattr("backend.agent.graph.RETRY_WAIT_SEC", 0)
    _, graph = make(database, catalog, [RuntimeError("429 RESOURCE_EXHAUSTED quota"), say("Recovered.")])
    assert text_of(run(graph, "hi", role="commuter")["messages"][-1].content) == "Recovered."  # the retry worked
    _, graph = make(database, catalog, [RuntimeError("429 RESOURCE_EXHAUSTED"), RuntimeError("429 RESOURCE_EXHAUSTED")])
    with pytest.raises(AgentBusy):
        run(graph, "hi", role="commuter", thread="thread-b-2")


def test_the_model_only_sees_the_recent_part_of_a_long_conversation(database, catalog):
    llm, graph = make(database, catalog, [say(f"answer {i}") for i in range(12)])
    for i in range(12):
        run(graph, f"question {i}", role="commuter", thread="thread-long-1")
    shown = llm.seen[-1]
    assert isinstance(shown[1], HumanMessage) and len(shown) <= 17  # system prompt + at most 16 messages, starting at a question
