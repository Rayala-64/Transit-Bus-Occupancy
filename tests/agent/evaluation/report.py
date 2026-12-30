"""Write reports atomically and apply a review to the exact captured run."""
import argparse
import json
from pathlib import Path

from tests.agent.evaluation.scoring import adjudicate, claim_candidates, summarize


def save(path, report):
    report["summary"] = summarize(report["cases"])
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def review_template(report):
    rows = []
    for row in report["cases"]:
        if "score" not in row:
            continue
        rows.append({"id": row["case"]["id"], "run_id": row["body"]["run_id"],
                     "correct": None, "relevant": None, "complete": None, "reason": "",
                     "claims": [], **({"suitable": None} if "actions" in row["case"] else {})})
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("report", type=Path)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--template", type=Path)
    group.add_argument("--apply", type=Path)
    args = parser.parse_args()
    report = json.loads(args.report.read_text(encoding="utf-8"))
    if args.template:
        with args.template.open("x", encoding="utf-8") as out:
            json.dump(review_template(report), out, indent=2)
    else:
        by_id = {row["case"]["id"]: row for row in report["cases"]}
        for review in json.loads(args.apply.read_text(encoding="utf-8")):
            row = by_id[review["id"]]
            if review["run_id"] != row["body"]["run_id"]:
                raise ValueError("Review belongs to a different execution")
            row["score"]["claim_candidates"] = claim_candidates(row["body"])
            adjudicate(row, review)
        save(args.report, report)
