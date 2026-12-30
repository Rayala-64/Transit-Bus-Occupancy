from tests.agent.evaluation.scoring import adjudicate, claim_candidates, score_execution, summarize

OCC = "analyze_occupancy_and_predictions"
HEAD = "analyze_headway_and_delays"


def body(traces):
    return {"tool_traces": traces, "events": [], "status": "DONE", "reply": "The current load is 91%.",
            "pending_action": None}


def test_wrong_vehicle_missing_and_unexpected_tools():
    case = {"tools": {OCC: {"vehicle_id": "A"}, HEAD: {"route": "foo"}}}
    traces = [{"tool": OCC, "args": {"vehicle_id": "B"}, "output": {"ok": True}},
              {"tool": "unexpected", "args": {}, "output": {}}]
    score = score_execution(case, body(traces), [])
    assert (score["tp"], score["fp"], score["fn"]) == (1, 1, 1)
    assert not score["arguments_pass"] and not score["tool_pass"]
    summary = summarize([{"case": {"role": "commuter"}, "status": "pending review", "score": score}])
    assert summary["metrics"]["f1"]["percent"] == 50


def test_context_and_incomplete_answer():
    response = body([{"tool": OCC, "args": {}, "output": {"load_pct": 88, "forecast_pct": 91}}])
    candidates = claim_candidates(response)
    assert candidates[0]["candidate_fields"] == ["tool_traces[0].output.forecast_pct"]
    row = {"score": {}, "case": {"role": "commuter"}, "body": response, "latency_ms": 50}
    adjudicate(row, {"correct": False, "complete": False, "relevant": True, "reason": "No boarding advice.",
                     "claims": [{"text": "current load is 91%", "supported": False, "evidence": "91 is the forecast."}]})
    assert row["status"] == "failed"


def test_proposal_cannot_ground_itself_and_wrong_target_fails():
    propose = "propose_fleet_intervention"
    request = {"action_type": "SHORT_TURN_BUS", "route": "1097", "vehicle_id": "A"}
    case = {"tools": {OCC: {"vehicle_id": "A"}, propose: [request]}, "actions": [request]}
    response = body([{"tool": OCC, "args": {"vehicle_id": "A"}, "output": {"ok": True, "load_pct": 88}},
                     {"tool": propose, "args": {**request, "rationale": "90% load"}, "output": {"rationale": "90%"}}])
    response.update(status="PENDING_APPROVAL", pending_action={"action_type": "SHORT_TURN_BUS", "route_id": "1097",
                    "target_vehicle_id": "B", "target_stop_name": None, "rationale": "90% load"},
                    events=[{"tools": [OCC]}, {"tools": [propose]}])
    score = score_execution(case, response, [])
    assert not score["intervention_structure"]
    assert score["claim_candidates"][0]["candidate_fields"] == []
    response["pending_action"]["target_vehicle_id"] = "A"
    assert score_execution(case, response, [])["intervention_structure"]
    response["events"] = [{"tools": [OCC, propose]}]
    assert not score_execution(case, response, [])["intervention_structure"]


def test_empty_report_preserves_unassessed_metrics():
    summary = summarize([])
    assert all(metric["percent"] is None for metric in summary["metrics"].values())
    assert summary["mean_latency_ms"] is None
