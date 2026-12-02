"""One command: tests, fresh experiment runs, result exports, and verification."""

import argparse
import json
import subprocess
import sys
from pathlib import Path

from care_compact.experiment import ROOT, run
from care_compact.reporting import generate
from verify_results import verify


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "results")
    args = parser.parse_args()
    subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"],
                   cwd=ROOT, check=True)
    rows, summary = run(ROOT / "configs/pilot.json", args.output)
    generate(rows, summary, args.output)
    reference = ROOT / "reference/semantic_results.json"
    if not reference.exists():
        raise FileNotFoundError("release reference missing; obtain the complete project archive")
    result = verify(args.output, reference)
    (args.output / "verification.json").write_text(json.dumps(result, indent=2) + "\n",
                                                  encoding="utf-8")
    print(json.dumps({"result": result, "output": str(args.output.resolve())}, indent=2))


if __name__ == "__main__":
    main()
