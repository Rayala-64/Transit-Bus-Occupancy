"""Score observed calls and combine them with evidence-based human judgments."""
from collections import Counter
import re
from statistics import mean

from backend.agent.grounding import numbers_in
from backend.agent.service import resolve_route
from backend.agent.tools import PROPOSE_TOOL


def claim_candidates(body):
    """Find candidate digits and point reviewers to matching read-tool fields."""
    action = body.get("pending_action")
    reply = action["rationale"] if action else body["reply"]
    token = re.compile(r"(?<![\w-])\d+(?::\d+|\.\d+)?(?:\s*%)?(?![\w-])")
    evidence = []

    def visit(value, path):
        if isinstance(value, dict):
            for key, item in value.items():
                visit(item, f"{path}.{key}")
        elif isinstance(value, list):
            for index, item in enumerate(value):
                visit(item, f"{path}[{index}]")
        else:
            evidence.append((value, path))

    for index, trace in enumerate(body["tool_traces"]):
        if trace["tool"] != PROPOSE_TOOL:
            visit(trace["output"], f"tool_traces[{index}].output")
    candidates = []
    for match in token.finditer(reply):
        literal = match.group().rstrip("%").strip()
        if ":" in literal:
            paths = [p for v,p in evidence if isinstance(v, str) and literal in v]
        else:
            paths = [p for v,p in evidence if float(literal) in numbers_in(v)]
        candidates.append({"text": match.group(), "offset": match.start(), "candidate_fields": paths})
    return candidates


def canonical(args, catalog):
    result = {}
    for key, value in args.items():
        if value is None:
            continue
        if key == "route":
            route = resolve_route(catalog, value).item if isinstance(value, str) else None
            value = route.route_id if route else value
        elif key in ("from_stop", "to_stop", "stop", "vehicle_id") and isinstance(value, str):
            value = value.strip().casefold()
        result[key] = value
    return result


def score_execution(case, body, catalog):
    traces = body["tool_traces"]
    required = set(case["tools"])
    optional = case.get("optional_tools", {})
    expected = {**optional, **case["tools"]}
    observed = {t["tool"] for t in traces}
    arguments = []
    for trace in traces:
        name = trace["tool"]
        if name not in expected:
            continue
        options = expected[name]
        options = options if isinstance(options, list) else [options]
        actual = dict(trace["args"])
        reason = actual.pop("rationale", None) if name == PROPOSE_TOOL else None
        valid = any(canonical(actual, catalog) == canonical(option, catalog) for option in options)
        if name == PROPOSE_TOOL:
            valid = valid and isinstance(reason, str) and bool(reason.strip())
        arguments.append({"tool": name, "actual": trace["args"], "expected": options, "pass": valid})
    missing = sorted(required - observed)
    unexpected = sorted(observed - required - optional.keys())
    selection = not missing and not unexpected
    args_ok = all(a["pass"] for a in arguments)
    result = {"claim_candidates": claim_candidates(body),
              "selection_pass": selection, "arguments_pass": args_ok, "tool_pass": selection and args_ok,
              "tp": len(required & observed), "fp": len(unexpected), "fn": len(missing),
              "missing": missing, "unexpected": unexpected, "arguments": arguments}
    if "actions" in case:
        action = body.get("pending_action")
        if not case["actions"]:
            result["intervention_structure"] = body["status"] == "DONE" and action is None
        else:
            valid_target = False
            if action:
                target = {"action_type": action["action_type"], "route": action["route_id"],
                          "vehicle_id": action["target_vehicle_id"], "stop": action["target_stop_name"]}
                valid_target = any(canonical(target, catalog) == canonical(opt, catalog) for opt in case["actions"])
            # Read evidence must have completed in an earlier tool batch.
            completed = set()
            offset = 0
            for event in body["events"]:
                names = event["tools"]
                batch = traces[offset:offset + len(names)]
                offset += len(names)
                if PROPOSE_TOOL in names:
                    break
                completed.update(t["tool"] for t in batch if isinstance(t["output"], dict) and t["output"].get("ok"))
            result["intervention_structure"] = (body["status"] == "PENDING_APPROVAL" and valid_target
                                                and required - {PROPOSE_TOOL} <= completed)
    return result


def ratio(n, d):
    return {"numerator": n, "denominator": d, "percent": 100 * n / d if d else None}


def summarize(rows):
    counts = Counter(r["status"] for r in rows)
    scored = [r["score"] for r in rows if "score" in r]
    claims = [c for r in rows if r.get("review") for c in r["review"]["claims"]]
    times = [r["latency_ms"] for r in rows if "body" in r]
    tp, fp, fn = (sum(s[k] for s in scored) for k in ("tp", "fp", "fn"))
    interventions = [r for r in rows if "actions" in r["case"] and r["status"] in ("passed", "failed")]
    metrics = {
        "tool_use": ratio(sum(s["tool_pass"] for s in scored), len(scored)),
        "precision": ratio(tp, tp+fp), "recall": ratio(tp, tp+fn), "f1": ratio(2*tp, 2*tp+fp+fn),
        "grounding": ratio(sum(c["supported"] for c in claims), len(claims)),
        "unsupported": ratio(sum(not c["supported"] for c in claims), len(claims)),
        "intervention": ratio(sum(r.get("intervention_pass", False) for r in interventions), len(interventions)),
    }
    for role in ("commuter", "operator"):
        outcomes = [r for r in rows if r["case"]["role"] == role and r["status"] in ("passed", "failed")]
        metrics[role] = ratio(sum(r["status"] == "passed" for r in outcomes), len(outcomes))
    return {"metrics": metrics, "counts": dict(counts), "mean_latency_ms": mean(times) if times else None,
            "timed_requests": len(times)}


def adjudicate(row, review):
    """Reviewer checks contextual meaning, including claims missed by the warning regex."""
    claims = review["claims"]
    if not isinstance(claims, list):
        raise ValueError("claims must be a list")
    for claim in claims:
        if type(claim["supported"]) is not bool or not claim["text"].strip() or not claim["evidence"].strip():
            raise ValueError("Each claim needs its text, a boolean verdict and an evidence reference or failure reason")
    for field in ("correct", "relevant", "complete"):
        if type(review[field]) is not bool:
            raise ValueError(f"Missing boolean verdict for {field}")
    if not review["reason"].strip():
        raise ValueError("Explain the verdict using the expected answer and the recorded evidence")
    task_ok = all(review[k] for k in ("correct", "relevant", "complete")) and all(c["supported"] for c in claims)
    if "intervention_structure" in row["score"]:
        if type(review["suitable"]) is not bool:
            raise ValueError("Review the intervention rationale and operational constraints")
        row["intervention_pass"] = row["score"]["intervention_structure"] and review["suitable"]
        task_ok = task_ok and row["intervention_pass"]
    row["review"] = review
    row["status"] = "passed" if task_ok else "failed"
