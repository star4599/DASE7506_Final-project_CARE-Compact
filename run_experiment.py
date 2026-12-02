"""Run the CPU-only controlled experiment and export JSON and CSV results."""

import argparse
from pathlib import Path

from care_compact.experiment import ROOT, run
from care_compact.reporting import generate


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=ROOT / "configs/pilot.json")
    parser.add_argument("--output", type=Path, default=ROOT / "results")
    parser.add_argument("--scenario", default=None, help="optional T1..T10 for debugging")
    args = parser.parse_args()
    rows, summary = run(args.config, args.output, args.scenario)
    generate(rows, summary, args.output)
    print(f"Completed {len(rows)} controlled scenario executions; no model calls or training.")
    for name, values in summary["policies"].items():
        false_accept = values["invalid_completion_acceptance_in_scope"]
        valid_accept = values["valid_completion_acceptance_in_scope"]
        boundary = values["boundary_invalid_completions_accepted"]
        print(f"{name}: in-scope invalid accepted {false_accept['numerator']}/{false_accept['denominator']}; "
              f"valid accepted {valid_accept['numerator']}/{valid_accept['denominator']}; "
              f"boundary invalid accepted {boundary}")
    print(f"Results: {args.output.resolve()}")


if __name__ == "__main__":
    main()
