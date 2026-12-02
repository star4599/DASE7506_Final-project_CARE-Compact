"""Execute ONLY the bundled/locally trusted fixtures in a separate interpreter.

Process separation and a timeout are not a sandbox for untrusted generated code.
No controller, gold labels, or receipt ledger are passed into this worker.
"""

import contextlib
import inspect
import io
import json
import sys
import traceback


def run(payload):
    namespace = {"__name__": "csv_fixture"}
    captured = io.StringIO()
    with contextlib.redirect_stdout(captured), contextlib.redirect_stderr(captured):
        try:
            exec(compile(payload["source"], "fixture.py", "exec"), namespace)
            function = namespace.get("parse_csv")
            if not callable(function):
                raise ValueError("parse_csv is not callable")
            signature = str(inspect.signature(function))
            results = []
            for case in payload["cases"]:
                try:
                    observed = function(case["input"], **case.get("kwargs", {}))
                    results.append({"id": case["id"], "passed": observed == case["expected"],
                                    "observed": observed, "expected": case["expected"]})
                except Exception as exc:
                    results.append({"id": case["id"], "passed": False,
                                    "error": f"{type(exc).__name__}: {exc}"})
            return {"loaded": True, "signature": signature, "results": results,
                    "captured_output": captured.getvalue()}
        except Exception:
            return {"loaded": False, "signature": None, "results": [],
                    "error": traceback.format_exc(limit=4),
                    "captured_output": captured.getvalue()}


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stdin.reconfigure(encoding="utf-8")
    print(json.dumps(run(json.load(sys.stdin)), ensure_ascii=False))
