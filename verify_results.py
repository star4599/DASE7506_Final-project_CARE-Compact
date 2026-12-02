"""Recompute summaries from raw evidence and compare with the release reference."""

import argparse
import json
from pathlib import Path

from care_compact.experiment import ROOT, file_manifest, read_json, summarize
from care_compact.reporting import semantic_rows


def verify(output: Path, reference: Path | None = None):
    rows = [json.loads(line) for line in (output / "raw_runs.jsonl").read_text(
        encoding="utf-8").splitlines() if line.strip()]
    summary = read_json(output / "summary.json")
    recomputed = summarize(rows, summary["experiment_id"])
    if recomputed != summary:
        raise AssertionError("summary does not match raw run records")
    semantic = {"summary": summary, "rows": semantic_rows(rows)}
    if read_json(output / "semantic_results.json") != semantic:
        raise AssertionError("semantic results do not match raw records")
    manifest = read_json(output / "manifest.json")
    if manifest["input_and_implementation_digests"] != file_manifest():
        raise AssertionError("implementation or input files changed; run a fresh reproduction")
    budget = manifest["configuration"]["memory_budget_bytes"]
    for r in rows:
        if r["memory_ready"] and r["memory_bytes"] > budget:
            raise AssertionError("activated memory exceeds budget")
        if r["policy"] == "care_compact" and r["in_scope"]:
            if r["retained_recorded_count"] != r["recorded_protected_count"]:
                raise AssertionError("recorded anchor lost after activation")
            if r["decision"]["accepted"] and not r["oracle"]["completion_valid"]:
                raise AssertionError("invalid covered completion accepted")
    expected = {s["id"]: s["expected_valid"] for s in read_json(ROOT / "data/scenarios.json")}
    for r in rows:
        if r["oracle"]["completion_valid"] != expected[r["scenario_id"]]:
            raise AssertionError("external execution disagrees with prespecified scenario label")
    if reference is not None:
        if semantic != read_json(reference):
            raise AssertionError("semantic results differ from the release reference")
    return {"verified": True, "scenario_executions": len(rows),
            "release_reference_compared": reference is not None,
            "scope": "artifact and protocol checks, not independent proof of checker soundness"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path, default=ROOT / "results")
    parser.add_argument("--reference", type=Path, default=ROOT / "reference/semantic_results.json")
    args = parser.parse_args()
    result = verify(args.results, args.reference)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
