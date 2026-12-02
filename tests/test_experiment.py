import unittest

from care_compact.core import POLICIES
from care_compact.experiment import ROOT, read_json, run_scenario, summarize


class ExperimentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = read_json(ROOT / "configs/pilot.json")
        cls.scenarios = read_json(ROOT / "data/scenarios.json")
        cls.rows = [run_scenario(s, p, cls.config) for s in cls.scenarios for p in POLICIES]

    def test_external_execution_agrees_with_protocol_labels(self):
        expected = {s["id"]: s["expected_valid"] for s in self.scenarios}
        for row in self.rows:
            with self.subTest(scenario=row["scenario_id"], policy=row["policy"]):
                self.assertEqual(row["oracle"]["completion_valid"], expected[row["scenario_id"]])

    def test_valid_controls_are_accepted_by_complete_method(self):
        controls = [r for r in self.rows if r["policy"] == "care_compact"
                    and r["oracle"]["completion_valid"]]
        self.assertTrue(controls)
        self.assertTrue(all(r["decision"]["accepted"] for r in controls))

    def test_gate_blocks_covered_invalid_completions(self):
        invalid = [r for r in self.rows if r["policy"] == "care_compact"
                   and r["in_scope"] and not r["oracle"]["completion_valid"]]
        self.assertEqual(len(invalid), 4)
        self.assertTrue(all(not r["decision"]["accepted"] for r in invalid))

    def test_extraction_failure_is_exposed_not_hidden(self):
        boundary = next(r for r in self.rows if r["scenario_id"] == "T10"
                        and r["policy"] == "care_compact")
        self.assertTrue(boundary["decision"]["accepted"])
        self.assertFalse(boundary["oracle"]["completion_valid"])
        self.assertEqual(boundary["retained_recorded_count"], 3)
        self.assertEqual(boundary["gold_protected_count"], 4)

    def test_rejected_memory_candidates_are_repaired_before_activation(self):
        for row in self.rows:
            if row["policy"] == "care_compact" and row["scenario_id"] in {"T2", "T3", "T9"}:
                self.assertFalse(row["first_candidate_ok"])
                self.assertEqual(row["candidate_rejections"], 1)
                self.assertEqual(row["retained_recorded_count"], row["recorded_protected_count"])

    def test_memory_evidence_and_anchors_fit_complete_budget(self):
        self.assertTrue(all(r["memory_bytes"] <= self.config["memory_budget_bytes"]
                            for r in self.rows if r["memory_ready"]))

    def test_summary_includes_overall_boundary_failure(self):
        summary = summarize(self.rows, self.config["experiment_id"])
        values = summary["policies"]["care_compact"]
        self.assertEqual(values["invalid_completion_acceptance_in_scope"]["numerator"], 0)
        self.assertEqual(values["invalid_completion_acceptance_all_cases"]["numerator"], 1)
        self.assertEqual(summary["scenario_executions"], 30)
        self.assertEqual(summary["model_calls"], 0)


if __name__ == "__main__":
    unittest.main()
