"""Executable finite-scope checks and receipt generation; no scenario labels."""

from __future__ import annotations

import ast
import json
import platform
import subprocess
import sys
from dataclasses import asdict
from pathlib import Path

from .core import Constraint, ConstraintStore, ReceiptLedger, digest, utc_now


def source_digest(source: str) -> str:
    # Stable across Git LF/CRLF checkout conventions.
    return digest(source.replace("\r\n", "\n").replace("\r", "\n"))


def execute_fixture(source: str, cases: list[dict], timeout: float = 5.0) -> dict:
    worker = Path(__file__).with_name("worker.py")
    try:
        result = subprocess.run(
            [sys.executable, "-I", str(worker)],
            input=json.dumps({"source": source, "cases": cases}),
            text=True, encoding="utf-8", capture_output=True,
            timeout=timeout, check=False,
        )
        if result.returncode != 0:
            return {"loaded": False, "results": [], "error": result.stderr[-2000:]}
        return json.loads(result.stdout)
    except (subprocess.TimeoutExpired, ValueError) as exc:
        return {"loaded": False, "results": [], "error": f"{type(exc).__name__}: {exc}"}


def check_static_imports(source: str, allowed: list[str]) -> tuple[bool, dict]:
    """Syntactic import-declaration policy, not arbitrary Python dependency safety."""
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return False, {"error": str(exc)}
    imports = []
    dynamic = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.extend(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imports.append("<relative>" if node.level else (node.module or "").split(".")[0])
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in {"__import__", "eval", "exec"}:
                dynamic.append(node.func.id)
            elif isinstance(node.func, ast.Attribute) and node.func.attr == "import_module":
                dynamic.append("import_module")
    disallowed = sorted(set(imports) - set(allowed))
    return not disallowed and not dynamic, {
        "imports": sorted(set(imports)), "disallowed": disallowed,
        "explicit_dynamic_constructs": sorted(set(dynamic)),
        "scope": "static declarations and selected explicit dynamic constructs only",
    }


def check_signature(source: str, spec: dict) -> tuple[bool, dict]:
    try:
        tree = ast.parse(source)
        functions = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                     and n.name == "parse_csv"]
        if len(functions) != 1 or isinstance(functions[0], ast.AsyncFunctionDef):
            return False, {"error": "expected one synchronous top-level parse_csv"}
        fn = functions[0]
        args = fn.args
        observed = {
            "posonly": [a.arg for a in args.posonlyargs],
            "positional": [a.arg for a in args.args],
            "kwonly": [a.arg for a in args.kwonlyargs],
            "vararg": args.vararg.arg if args.vararg else None,
            "kwarg": args.kwarg.arg if args.kwarg else None,
            "defaults": [ast.literal_eval(x) for x in args.defaults],
            "kw_defaults": [ast.literal_eval(x) if x is not None else None
                            for x in args.kw_defaults],
            "decorated": bool(fn.decorator_list),
        }
        return observed == spec, {"observed": observed, "expected": spec}
    except (SyntaxError, ValueError, TypeError) as exc:
        return False, {"error": f"{type(exc).__name__}: {exc}"}


class CheckExecutor:
    def __init__(self, cases: list[dict], ledger: ReceiptLedger, timeout: float = 5.0):
        self.cases, self.ledger, self.timeout = cases, ledger, timeout
        self.fingerprint = digest({
            "runtime": platform.python_version(), "implementation": platform.python_implementation(),
            "checker": Path(__file__).read_text(encoding="utf-8"),
            "worker": Path(__file__).with_name("worker.py").read_text(encoding="utf-8"),
            "core": Path(__file__).with_name("core.py").read_text(encoding="utf-8"),
        })

    def scope_for(self, c: Constraint) -> str:
        return digest({"constraint": asdict(c), "suite": self.cases,
                       "checker_fingerprint": self.fingerprint})

    def run(self, store: ConstraintStore, source: str, *, skip: set[str] | None = None):
        skip = skip or set()
        artifact = source_digest(source)
        receipts = []
        run_functional = any(c.predicate == "regression" and c.id not in skip
                             for c in store.constraints)
        started = utc_now()
        functional = execute_fixture(source, self.cases, self.timeout) if run_functional else None
        for c in sorted(store.constraints, key=lambda c: c.predicate == "tests_current"):
            if c.id in skip:
                continue
            if c.predicate == "static_imports":
                passed, details = check_static_imports(source, c.params["allowed"])
                tool = "ast_static_import_policy"
            elif c.predicate == "signature":
                passed, details = check_signature(source, c.params["spec"])
                tool = "ast_signature_policy"
            elif c.predicate == "regression":
                details = functional or {"loaded": False, "results": []}
                passed = bool(functional and functional["loaded"] and
                              len(functional["results"]) == len(self.cases) and
                              all(r["passed"] for r in functional["results"]))
                tool = "subprocess_csv_regression"
            elif c.predicate == "tests_current":
                passed = functional is not None and functional.get("loaded", False)
                details = {"executed": passed, "case_count": len(self.cases) if passed else 0,
                           "suite_digest": digest(self.cases), "artifact_digest": artifact}
                tool = "current_test_execution_record"
            else:
                passed, details, tool = False, {"error": "unsupported predicate"}, "unavailable"
            receipts.append(self.ledger.issue(c, artifact, self.scope_for(c), bool(passed),
                                              tool, details, started))
        return receipts, functional
