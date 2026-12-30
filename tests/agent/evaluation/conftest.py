import hashlib
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pytest

from backend.agent.settings import load_agent_settings
from tests.agent.evaluation.report import save

REPORT = pytest.StashKey[dict]()


def pytest_collection_modifyitems(config, items):
    mode = config.getoption("--agent-eval")
    selected = [item for item in items if item.get_closest_marker("evaluation")]
    if not mode:
        for item in selected:
            item.add_marker(pytest.mark.skip(reason="use --agent-eval to run the benchmark"))
        return
    catalog = Path(__file__).with_name("cases.json")
    report = {"schema_version": 1, "mode": mode, "catalog_size": 60,
              "model": load_agent_settings().llm_model if mode == "gemini" else "ScriptedChat",
              "catalog_sha256": hashlib.sha256(catalog.read_bytes()).hexdigest(),
              "revision": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
              "started_at": datetime.now(timezone.utc).isoformat(), "cases": []}
    config.stash[REPORT] = report
    for item in selected:
        item.eval_row = {"case": item.callspec.params["case"], "status": "not run"}


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    result = outcome.get_result()
    row = getattr(item, "eval_row", None)
    if row is None:
        return
    report = item.config.stash[REPORT]
    if result.when == "setup":
        report["cases"].append(row)
    if result.skipped:
        row.update(status="skipped", reason=str(result.longrepr[-1]))
    elif result.failed:
        row.update(status="failed", reason=str(call.excinfo.value)[:800])
    if result.when == "teardown":
        save(Path(item.config.getoption("--eval-report")), report)
