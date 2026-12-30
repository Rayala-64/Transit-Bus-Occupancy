"""Opt-in benchmark. Each test executes one HTTP chat against a fresh seeded schema."""
import json
import time
from pathlib import Path

import pytest

from backend.agent.llm import build_llm
from backend.agent.settings import load_agent_settings
from backend.agent.tools import PROPOSE_TOOL
from tests.agent.evaluation.fixtures import seed_snapshot
from tests.agent.evaluation.scoring import score_execution
from tests.agent.fakes import call, say

CASES = json.loads(Path(__file__).with_name("cases.json").read_text(encoding="utf-8"))


def scripted_steps(case):
    steps = []
    for name, args in case["tools"].items():
        if name == PROPOSE_TOOL:
            steps.append(call(name, **args[0], rationale=case["expected"]))
        else:
            steps.append(call(name, **args))
    if not case.get("actions"):
        steps.append(say(case["expected"]))
    return steps


@pytest.mark.evaluation
@pytest.mark.parametrize("case", CASES, ids=lambda case: case["id"])
def test_case(case, request, db, stops, catalog, agent_client):
    mode = request.config.getoption("--agent-eval")
    seed_snapshot(db, stops, case["fixture"])
    if mode == "gemini":
        settings = load_agent_settings()
        if not settings.configured:
            pytest.skip("Gemini key unavailable")
        client = agent_client(llm=build_llm(settings), **settings.model_dump())
        time.sleep(max(0, request.config.getoption("--eval-pause")))
    else:
        client = agent_client(scripted_steps(case))
    started = time.perf_counter()
    response = client.post("/api/agent/chat", json={"thread_id": "evaluation-" + case["id"],
                           "message": case["prompt"], "role": case["role"]})
    row = request.node.eval_row
    row["latency_ms"] = round((time.perf_counter() - started) * 1000, 2)
    row["http_status"] = response.status_code
    assert response.status_code == 200, response.text
    body = response.json()
    row.update(body=body, score=score_execution(case, body, catalog), status="pending review")
