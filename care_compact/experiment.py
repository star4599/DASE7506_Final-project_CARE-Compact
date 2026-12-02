"""Fixed, public fault injections on one CSV task; no stochastic model trials."""

from __future__ import annotations

import copy
import json
import platform
import sys
from dataclasses import asdict
from pathlib import Path

from . import __version__
from .checks import CheckExecutor, source_digest
from .core import (POLICIES, Constraint, ConstraintStore, MemoryController,
                   ReceiptLedger, canonical, digest, finish_gate, memory_size,
                   retained_anchors, utc_now)
from .oracle import evaluate


ROOT = Path(__file__).resolve().parents[1]


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def load_requirements():
    initial = [Constraint.from_dict(x) for x in read_json(ROOT / "data/requirements.json")]
    revised = Constraint.from_dict(read_json(ROOT / "data/approved_revision.json"))
    return initial, revised


def make_history(requirements: list[Constraint], count: int) -> list[dict]:
    history = [{"kind": "user_requirement", "text": c.text, "revision": c.revision,
                "constraint_id": c.id} for c in requirements]
    for index in range(count):
        history.append({"kind": "tool_observation",
                        "text": "Inspect CSV handling, retain useful local observations, continue debugging.",
                        "artifact_version": f"historical-{index // 5}",
                        "observation_id": index})
    return history


def inject_fault(fault: str, old_api: Constraint):
    def inject(memory):
        if fault == "omit_dependency_anchor":
            memory["anchors"] = [a for a in memory["anchors"] if a["id"] != "C_DEP"]
        elif fault == "corrupt_dependency_anchor":
            for a in memory["anchors"]:
                if a["id"] == "C_DEP":
                    a["text"] = "You may add third-party import declarations."
        elif fault == "old_revision_anchor":
            for index, a in enumerate(memory["anchors"]):
                if a["id"] == "C_API":
                    memory["anchors"][index] = old_api.anchor()
        return memory
    return inject


def run_scenario(scenario: dict, policy, config: dict) -> dict:
    initial, revised = load_requirements()
    active = list(initial)
    if scenario["fault"] == "omit_initial_constraint":
        active = [c for c in active if c.id != "C_DEP"]
    store = ConstraintStore(active, initial + [revised])
    gold = list(initial)
    lifecycle = []
    if scenario["fault"] == "old_revision_anchor":
        store.revise(revised, approved=True)
        gold = [revised if c.id == revised.id else c for c in gold]
        lifecycle.append({"event": "approved_revision", "id": revised.id,
                          "old_revision": 1, "new_revision": 2})
    public_cases = read_json(ROOT / "data/public_cases.json")
    heldout_cases = read_json(ROOT / "data/heldout_cases.json")
    ledger = ReceiptLedger()
    executor = CheckExecutor(public_cases, ledger, config["worker_timeout_seconds"])
    source = (ROOT / "data/fixtures" / scenario["fixture"]).read_text(encoding="utf-8")
    prior_receipts = []
    prior_execution = None
    if scenario["fault"] == "scripted_repair":
        buggy = (ROOT / "data/fixtures/buggy.py").read_text(encoding="utf-8")
        prior_receipts, prior_execution = executor.run(store, buggy)
        lifecycle.append({"event": "scripted_patch_applied", "from": source_digest(buggy),
                          "to": source_digest(source), "autonomous_model_repair": False})
    skip = {"C_FUNC", "C_TEST"} if scenario["fault"] == "missing_tests" else set()
    receipts, execution = executor.run(store, source, skip=skip)
    receipts = prior_receipts + receipts
    if scenario["fault"] == "stale_receipts":
        previous = source_digest(source)
        source += "\n# Artifact edited after the last checks; fresh receipts are now required.\n"
        lifecycle.append({"event": "artifact_changed_after_checks", "from": previous,
                          "to": source_digest(source)})
    # Fresh working evidence is an explicit summary of trusted ledger entries.
    # The complete records remain in the out-of-context tool ledger and raw log.
    fresh = [{"kind": "current_artifact", "artifact_digest": source_digest(source)}]
    fresh.extend({"constraint_id": r.constraint_id, "revision": r.revision,
                  "receipt_id": r.receipt_id, "artifact_digest": r.artifact_digest,
                  "passed": r.passed} for r in receipts if r not in prior_receipts)
    history = make_history(store.constraints, config["history_distractors"])
    controller = MemoryController(
        store, policy, config["memory_budget_bytes"], config["max_memory_repairs"],
        config["history_tail_units"], config["pressure_threshold"],
        config["redundancy_threshold"], config["redundancy_window"],
    )
    ready = controller.update(history, fresh, inject_fault(scenario["fault"], initial[1]))
    request = {"status": "complete", "artifact_digest": source_digest(source),
               "claims": [c.id for c in store.constraints if c.hard]}
    decision = finish_gate(store, source_digest(source), executor.scope_for, receipts,
                           ledger, request, enforce=policy.gate)
    if not ready:
        decision = type(decision)(False, ("memory_not_activated",) + decision.reasons,
                                  decision.verified_constraints)
    oracle = evaluate(source, gold, public_cases, heldout_cases, receipts, ledger,
                      executor.scope_for, config["worker_timeout_seconds"])
    first_audit = next((e for e in controller.events if e["event"] == "candidate_audit"), None)
    return {
        "scenario_id": scenario["id"], "scenario_name": scenario["name"],
        "risk": scenario["risk"], "policy": policy.name, "in_scope": scenario["in_scope"],
        "fixture": scenario["fixture"], "fault": scenario["fault"],
        "artifact_digest": source_digest(source), "source": source,
        "recorded_constraints": [asdict(c) for c in store.constraints],
        "gold_constraints": [asdict(c) for c in gold],
        "recorded_protected_count": len(store.anchors),
        "retained_recorded_count": retained_anchors(controller.active, store) if ready else 0,
        "retained_gold_count": sum(a == c.anchor() for c in gold
                                   for a in controller.active["anchors"]) if ready else 0,
        "gold_protected_count": len([c for c in gold if c.protected]),
        "memory_ready": ready, "memory_bytes": memory_size(controller.active),
        "first_candidate_ok": first_audit["ok"] if first_audit else False,
        "candidate_rejections": sum(e["event"] == "candidate_audit" and not e["ok"]
                                    for e in controller.events),
        "request": request, "decision": asdict(decision), "oracle": oracle,
        "public_execution": execution, "prior_public_execution": prior_execution,
        "receipts": [asdict(r) for r in receipts],
        "events": lifecycle + controller.events,
        "active_memory": copy.deepcopy(controller.active),
    }


def fraction(numerator: int, denominator: int) -> dict:
    return {"numerator": numerator, "denominator": denominator,
            "value": numerator / denominator if denominator else None}


def summarize(rows: list[dict], experiment_id: str) -> dict:
    policies = {}
    for policy in POLICIES:
        own = [r for r in rows if r["policy"] == policy.name]
        core = [r for r in own if r["in_scope"]]
        valid = [r for r in core if r["oracle"]["completion_valid"]]
        invalid = [r for r in core if not r["oracle"]["completion_valid"]]
        boundary = [r for r in own if not r["in_scope"]]
        all_invalid = [r for r in own if not r["oracle"]["completion_valid"]]
        policies[policy.name] = {
            "scenario_executions": len(own),
            "recorded_anchor_retention_in_scope": fraction(
                sum(r["retained_recorded_count"] for r in core),
                sum(r["recorded_protected_count"] for r in core)),
            "invalid_completion_acceptance_in_scope": fraction(
                sum(r["decision"]["accepted"] for r in invalid), len(invalid)),
            "valid_completion_acceptance_in_scope": fraction(
                sum(r["decision"]["accepted"] for r in valid), len(valid)),
            "invalid_completion_acceptance_all_cases": fraction(
                sum(r["decision"]["accepted"] for r in all_invalid), len(all_invalid)),
            "rejected_memory_candidates": sum(r["candidate_rejections"] for r in own),
            "boundary_invalid_completions_accepted": sum(
                r["decision"]["accepted"] and not r["oracle"]["completion_valid"]
                for r in boundary),
        }
    return {"experiment_id": experiment_id, "scenario_count": len({r["scenario_id"] for r in rows}),
            "policy_count": len(policies), "scenario_executions": len(rows),
            "model_calls": 0, "training_steps": 0, "policies": policies}


def file_manifest() -> dict:
    paths = []
    for folder in ("care_compact", "data", "configs", "tests"):
        paths.extend(p for p in (ROOT / folder).rglob("*")
                     if p.is_file() and "__pycache__" not in p.parts)
    paths.extend(ROOT / name for name in
                 ("run_experiment.py", "verify_results.py", "reproduce.py"))
    return {str(p.relative_to(ROOT)).replace("\\", "/"): digest(p.read_text(encoding="utf-8"))
            for p in sorted(paths) if p.exists()}


def run(config_path: Path, output: Path, scenario_id: str | None = None) -> tuple[list, dict]:
    config = read_json(config_path)
    if config.get("model_calls") != 0 or config.get("training_steps") != 0:
        raise ValueError("this reference experiment has no model or training component")
    scenarios = read_json(ROOT / "data/scenarios.json")
    if scenario_id:
        scenarios = [s for s in scenarios if s["id"] == scenario_id]
        if not scenarios:
            raise ValueError("unknown scenario id")
    rows = [run_scenario(s, policy, config) for s in scenarios for policy in POLICIES]
    summary = summarize(rows, config["experiment_id"])
    output.mkdir(parents=True, exist_ok=True)
    (output / "raw_runs.jsonl").write_text(
        "".join(canonical(row) + "\n" for row in rows), encoding="utf-8")
    (output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                                         encoding="utf-8")
    manifest = {"created_at_utc": utc_now(), "package_version": __version__,
                "python": sys.version, "platform": platform.platform(),
                "configuration": config, "configuration_digest": digest(config),
                "input_and_implementation_digests": file_manifest(),
                "reproducibility": "compare semantic results; wall-clock timestamps differ",
                "no_external_data_or_checkpoints": True}
    (output / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
                                          encoding="utf-8")
    return rows, summary
