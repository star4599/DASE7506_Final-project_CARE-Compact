"""External finite-scope evaluator, separate from controller acceptance.

It uses full approved requirements (including the deliberately unextracted
constraint in T10), runtime signature inspection, and extra CSV cases.
It never reads a policy decision or a scenario's expected label.
Shared Python parsing/runtime and trusted receipt primitives remain assumptions;
this is not a proof that every checker is sound for arbitrary programs.
"""

from __future__ import annotations

import ast

from .checks import execute_fixture, source_digest
from .core import Constraint, Receipt, ReceiptLedger


def evaluate(source: str, requirements: list[Constraint], public_cases: list[dict],
             heldout_cases: list[dict], receipts: list[Receipt], ledger: ReceiptLedger,
             scope_for, timeout: float) -> dict:
    errors = []
    artifact_errors = []
    execution = execute_fixture(source, public_cases + heldout_cases, timeout)
    for c in requirements:
        if c.predicate == "static_imports":
            try:
                imported = set()
                for node in ast.walk(ast.parse(source)):
                    if isinstance(node, ast.Import):
                        imported.update(a.name.split(".")[0] for a in node.names)
                    elif isinstance(node, ast.ImportFrom):
                        imported.add("<relative>" if node.level else (node.module or "").split(".")[0])
                if imported - set(c.params["allowed"]):
                    artifact_errors.append(f"gold_static_import_violation:{c.id}")
            except SyntaxError:
                artifact_errors.append("gold_unparseable_artifact")
        elif c.predicate == "signature":
            if execution.get("signature") != c.params["runtime_signature"]:
                artifact_errors.append(f"gold_runtime_signature_violation:{c.id}")
        elif c.predicate == "regression":
            if (not execution["loaded"] or
                    len(execution["results"]) != len(public_cases) + len(heldout_cases) or
                    not all(r["passed"] for r in execution["results"])):
                artifact_errors.append(f"gold_regression_violation:{c.id}")
    errors.extend(artifact_errors)
    evidence_errors = []
    for c in requirements:
        relevant = [r for r in receipts if r.constraint_id == c.id]
        if not relevant:
            evidence_errors.append(f"gold_missing_evidence:{c.id}")
            continue
        latest = relevant[-1]
        if not ledger.authentic(latest):
            evidence_errors.append(f"gold_untrusted_evidence:{c.id}")
        elif (latest.artifact_digest != source_digest(source) or
              latest.revision != c.revision or latest.scope_digest != scope_for(c)):
            evidence_errors.append(f"gold_stale_evidence:{c.id}")
        elif not latest.passed:
            evidence_errors.append(f"gold_failed_evidence:{c.id}")
    errors.extend(evidence_errors)
    return {"artifact_valid": not artifact_errors, "evidence_valid": not evidence_errors,
            "completion_valid": not errors, "reasons": errors,
            "public_and_heldout_execution": execution}
