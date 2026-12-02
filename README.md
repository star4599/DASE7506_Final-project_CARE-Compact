# CARE-Compact

CPU-only controlled validation of constraint-anchor protection, memory auditing,
approved constraint revisions, and completion checking on a CSV-repair task.

## Environment

- Python 3.10 or newer; verified with Python 3.11.3.
- Python standard library only. No package installation is needed.
- All inputs and test fixtures are included in `data/`.
- No external dataset, model weights, training checkpoint, GPU, API key, or
  network access is required.

## Reproduce

Open a terminal in this directory and run:

```sh
python reproduce.py
```

The command runs 38 automated checks, executes all 10 scenarios under three
configurations, exports the results, and compares stable outcomes with
`reference/semantic_results.json`. A failed check produces a nonzero exit code.
The reference is used after execution, not by the controller.

To choose an output directory:

```sh
python reproduce.py --output reproduction_check
```

Individual commands:

```sh
python -m unittest discover -s tests -v
python run_experiment.py
python verify_results.py
```

## Files

| Directory or file | Purpose |
| --- | --- |
| `care_compact/` | Controller, checks, execution worker, evaluator, and result export |
| `configs/pilot.json` | Experiment configuration |
| `data/` | Requirements, approved revision, scenarios, CSV cases, and code fixtures |
| `tests/` | Automated mechanism and experiment checks |
| `reference/semantic_results.json` | Frozen semantic outcomes for reproduction comparison |
| `reproduce.py` | Complete reproduction command |
| `run_experiment.py` | Experiment runner |
| `verify_results.py` | Raw-result and reference verification |

## Outputs

The default output directory is `results/`, created when the experiment runs.

| File | Content |
| --- | --- |
| `raw_runs.jsonl` | Actual checks, observed outputs, receipts, memory audits, and decisions |
| `summary.json` | Aggregate counts and denominators |
| `semantic_results.json` | Stable per-scenario outcomes and summary |
| `per_scenario.csv` | Individual scenario/configuration results |
| `main_table.csv` | Aggregate result table |
| `manifest.json` | Runtime, configuration, and implementation/input digests |
| `verification.json` | Reproduction verification status |

Raw timestamps and environment-specific receipt digests can differ; semantic
outcomes are compared. Editing inputs or source requires a fresh run.

## Experiment scope

This is deterministic fault injection using fixed code fixtures, not sampled LLM
trajectories. The working-memory budget is 4096 UTF-8 bytes, not model tokens.
T1-T9 assume correctly recorded constraints. T10 deliberately omits an initial
constraint and exposes a completion-checking failure; it remains included in
the reference and overall counts. The worker executes locally trusted fixtures
in a separate process with a timeout, not a sandbox for arbitrary programs.
