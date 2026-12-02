"""Export reproducible experiment results as JSON and CSV only."""

import csv
import json
from pathlib import Path


def ratio(value):
    return f"{value['numerator']}/{value['denominator']}"


def semantic_rows(rows):
    """Stable contract outputs; exclude timestamps, environment hashes and paths."""
    return [{"scenario_id": r["scenario_id"], "policy": r["policy"],
             "in_scope": r["in_scope"], "accepted": r["decision"]["accepted"],
             "oracle_valid": r["oracle"]["completion_valid"],
             "artifact_valid": r["oracle"]["artifact_valid"],
             "recorded_protected_count": r["recorded_protected_count"],
             "retained_recorded_count": r["retained_recorded_count"],
             "retained_gold_count": r["retained_gold_count"],
             "first_candidate_ok": r["first_candidate_ok"],
             "candidate_rejections": r["candidate_rejections"],
             "decision_reasons": list(r["decision"]["reasons"])} for r in rows]


def generate(rows, summary, output: Path):
    """Write actual results without generating manuscript text or suggestions."""
    if not rows:
        raise ValueError("cannot export an empty experiment")
    output.mkdir(parents=True, exist_ok=True)
    details = semantic_rows(rows)
    with (output / "per_scenario.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(details[0]))
        writer.writeheader()
        for row in details:
            writer.writerow({**row, "decision_reasons": "; ".join(row["decision_reasons"])})
    (output / "semantic_results.json").write_text(
        json.dumps({"summary": summary, "rows": details}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")
    headers = ["Configuration", "Retained anchors (scope)", "Invalid accepted (scope)",
               "Valid accepted (scope)", "Invalid accepted (ALL)"]
    with (output / "main_table.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(headers)
        for name, value in summary["policies"].items():
            writer.writerow([
                name,
                ratio(value["recorded_anchor_retention_in_scope"]),
                ratio(value["invalid_completion_acceptance_in_scope"]),
                ratio(value["valid_completion_acceptance_in_scope"]),
                ratio(value["invalid_completion_acceptance_all_cases"]),
            ])
