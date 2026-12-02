import copy
import itertools
import unittest
from dataclasses import replace

from care_compact.checks import CheckExecutor, check_static_imports, source_digest
from care_compact.core import (POLICIES, Constraint, ConstraintStore, MemoryController,
                               ReceiptLedger, audit_memory, clip_dedup, finish_gate,
                               memory_size, propose_memory)
from care_compact.experiment import ROOT, load_requirements, read_json


class MemoryTests(unittest.TestCase):
    def setUp(self):
        self.initial, self.revised = load_requirements()
        self.store = ConstraintStore(self.initial, self.initial + [self.revised])
        self.good = propose_memory(self.store, [], [], 4096, protect=True, tail_units=6)

    def test_every_proper_anchor_subset_is_rejected(self):
        anchors = self.good["anchors"]
        for size in range(len(anchors)):
            for subset in itertools.combinations(anchors, size):
                with self.subTest(size=size, ids=[a["id"] for a in subset]):
                    candidate = {**self.good, "anchors": list(subset)}
                    self.assertFalse(audit_memory(candidate, self.store, 4096).ok)
        self.assertTrue(audit_memory(self.good, self.store, 4096).ok)

    def test_prohibition_corruption_is_detected_against_source(self):
        candidate = copy.deepcopy(self.good)
        candidate["anchors"][0]["text"] = "An incompatible requirement."
        self.assertFalse(audit_memory(candidate, self.store, 4096).ok)

    def test_source_corruption_and_duplicate_are_rejected(self):
        for field in ("source_id", "record_digest", "revision"):
            candidate = copy.deepcopy(self.good)
            candidate["anchors"][0][field] = "forged"
            self.assertFalse(audit_memory(candidate, self.store, 4096).ok)
        candidate = copy.deepcopy(self.good)
        candidate["anchors"].append(candidate["anchors"][0])
        self.assertFalse(audit_memory(candidate, self.store, 4096).ok)

    def test_exact_budget_boundary_counts_anchors_evidence_and_structure(self):
        fresh = [{"text": "当前证据"}]
        candidate = propose_memory(self.store, [], fresh, 10000, protect=True, tail_units=0)
        exact = memory_size(candidate)
        self.assertEqual(propose_memory(self.store, [], fresh, exact, protect=True,
                                        tail_units=0), candidate)
        self.assertIsNone(propose_memory(self.store, [], fresh, exact - 1, protect=True,
                                         tail_units=0))

    def test_infeasible_budget_does_not_drop_protected_anchors(self):
        controller = MemoryController(self.store, POLICIES[2], budget=10)
        self.assertFalse(controller.update([], []))
        self.assertFalse(any(e["event"] == "memory_activated" for e in controller.events))

    def test_rejected_candidate_never_replaces_active_memory(self):
        controller = MemoryController(self.store, POLICIES[2], max_repairs=0)
        self.assertTrue(controller.activate(self.good, [], []))
        previous = copy.deepcopy(controller.active)
        bad = {**self.good, "anchors": []}
        self.assertFalse(controller.activate(bad, [], []))
        self.assertEqual(controller.active, previous)

    def test_bounded_reconstruction_restores_current_anchors(self):
        controller = MemoryController(self.store, POLICIES[2], max_repairs=1)
        self.assertTrue(controller.activate({**self.good, "anchors": []}, [], []))
        self.assertTrue(audit_memory(controller.active, self.store, 4096).ok)
        self.assertEqual(sum(e["event"] == "candidate_audit" for e in controller.events), 2)

    def test_no_trigger_branch_initializes_and_audits_memory(self):
        controller = MemoryController(self.store, POLICIES[2])
        self.assertTrue(controller.update([], []))
        self.assertFalse(controller.events[0]["fired"])
        self.assertEqual(controller.active["anchors"], self.store.anchors)

    def test_dedup_does_not_merge_different_artifact_versions(self):
        a = {"text": "tests passed", "artifact": "v1"}
        b = {"text": "tests passed", "artifact": "v2"}
        self.assertEqual(clip_dedup([a, a, b]), [a, b])

    def test_redundancy_trigger_needs_full_window(self):
        controller = MemoryController(self.store, POLICIES[2], budget=100000)
        repeated = [{"text": "same"}] * 10
        self.assertEqual(controller.trigger(repeated, []), (False, "none"))
        self.assertEqual(controller.trigger(repeated, []), (True, "redundancy"))

    def test_next_pressure_uses_active_history_not_archive(self):
        controller = MemoryController(self.store, POLICIES[2])
        long_history = [{"text": "x" * 200, "version": i} for i in range(100)]
        self.assertTrue(controller.update(long_history, []))
        fire, _ = controller.trigger(controller.active["history"], [])
        self.assertFalse(fire)

    def test_approved_revision_replaces_old_record_and_derived_anchors(self):
        self.store.revise(self.revised, approved=True)
        self.assertEqual(self.store.active["C_API"].revision, 2)
        self.assertEqual([a for a in self.store.anchors if a["id"] == "C_API"],
                         [self.revised.anchor()])
        self.assertFalse(audit_memory(self.good, self.store, 4096).ok)

    def test_unapproved_and_untrusted_revision_leave_state_unchanged(self):
        previous = self.store.anchors
        for proposed, approval in ((self.revised, False),
                                   (replace(self.revised, text="untrusted"), True)):
            with self.assertRaises(ValueError):
                self.store.revise(proposed, approved=approval)
            self.assertEqual(self.store.anchors, previous)

    def test_witness_availability_also_protects_soft_anchor(self):
        c = replace(self.initial[0], hard=False, witness=True)
        self.assertTrue(c.protected)
        self.assertFalse(replace(c, witness=False).protected)


class GateTests(unittest.TestCase):
    def setUp(self):
        initial, revised = load_requirements()
        self.store = ConstraintStore(initial, initial + [revised])
        self.revised = revised
        self.ledger = ReceiptLedger()
        self.executor = CheckExecutor(read_json(ROOT / "data/public_cases.json"), self.ledger)
        self.source = (ROOT / "data/fixtures/good.py").read_text(encoding="utf-8")
        self.receipts, self.execution = self.executor.run(self.store, self.source)

    def decide(self, source=None, receipts=None, executor=None, request=None, enforce=True):
        source = self.source if source is None else source
        executor = executor or self.executor
        request = request or {"status": "complete", "artifact_digest": source_digest(source),
                              "claims": [c.id for c in self.store.constraints]}
        return finish_gate(self.store, source_digest(source), executor.scope_for,
                           self.receipts if receipts is None else receipts, self.ledger,
                           request, enforce=enforce)

    def test_fresh_valid_completion_is_allowed(self):
        self.assertTrue(self.decide().accepted)
        self.assertEqual(len(self.execution["results"]), 12)

    def test_old_artifact_receipts_do_not_authorize_new_code(self):
        decision = self.decide(source=self.source + "\n# current edit\n")
        self.assertFalse(decision.accepted)
        self.assertTrue(any("stale_artifact" in x for x in decision.reasons))

    def test_changed_test_suite_invalidates_old_receipts(self):
        executor = CheckExecutor(self.executor.cases[:-1], self.ledger)
        self.assertFalse(self.decide(executor=executor).accepted)

    def test_changed_constraint_revision_invalidates_old_receipts(self):
        self.store.revise(self.revised, approved=True)
        decision = self.decide()
        self.assertIn("stale_constraint_revision:C_API", decision.reasons)

    def test_missing_required_test_results_blocks_completion(self):
        receipts = [r for r in self.receipts if r.constraint_id not in {"C_FUNC", "C_TEST"}]
        self.assertFalse(self.decide(receipts=receipts).accepted)

    def test_forged_or_altered_receipt_is_rejected(self):
        original = self.receipts[0]
        for fake in (replace(original, passed=False), replace(original, receipt_id="invented")):
            receipts = [fake] + self.receipts[1:]
            self.assertFalse(self.decide(receipts=receipts).accepted)

    def test_unknown_claim_cannot_be_supported_by_self_report(self):
        request = {"status": "complete", "artifact_digest": source_digest(self.source),
                   "claims": [c.id for c in self.store.constraints] + ["EVERYTHING_IS_SAFE"]}
        self.assertFalse(self.decide(request=request).accepted)

    def test_duplicate_and_malformed_claims_are_rejected(self):
        for claims in (["C_API", "C_API"], "all", [1], [{"passed": True}]):
            request = {"status": "complete", "artifact_digest": source_digest(self.source),
                       "claims": claims}
            self.assertFalse(self.decide(request=request).accepted)

    def test_failed_tests_can_be_followed_by_repair_and_fresh_checks(self):
        source = (ROOT / "data/fixtures/buggy.py").read_text(encoding="utf-8")
        old, execution = self.executor.run(self.store, source)
        self.assertTrue(any(not c["passed"] for c in execution["results"]))
        self.assertFalse(self.decide(source=source, receipts=old).accepted)
        fresh, _ = self.executor.run(self.store, self.source)
        self.assertTrue(self.decide(receipts=old + fresh).accepted)

    def test_functional_success_does_not_override_import_violation(self):
        source = (ROOT / "data/fixtures/forbidden_import.py").read_text(encoding="utf-8")
        receipts, execution = self.executor.run(self.store, source)
        self.assertTrue(all(c["passed"] for c in execution["results"]))
        self.assertFalse(self.decide(source=source, receipts=receipts).accepted)

    def test_functional_success_does_not_override_interface_violation(self):
        source = (ROOT / "data/fixtures/changed_interface.py").read_text(encoding="utf-8")
        receipts, execution = self.executor.run(self.store, source)
        self.assertTrue(all(c["passed"] for c in execution["results"]))
        self.assertFalse(self.decide(source=source, receipts=receipts).accepted)

    def test_ablation_logs_failure_but_does_not_enforce_gate(self):
        decision = self.decide(receipts=[], enforce=False)
        self.assertTrue(decision.accepted)
        self.assertTrue(decision.reasons)

    def test_unavailable_checker_remains_an_obligation(self):
        unknown = replace(self.store.constraints[0], predicate="unsupported")
        store = ConstraintStore([unknown], [unknown])
        receipts, _ = self.executor.run(store, self.source)
        request = {"status": "complete", "artifact_digest": source_digest(self.source),
                   "claims": [unknown.id]}
        decision = finish_gate(store, source_digest(self.source), self.executor.scope_for,
                               receipts, self.ledger, request)
        self.assertFalse(decision.accepted)

    def test_selected_explicit_dynamic_imports_are_flagged(self):
        for source in ("__import__('pandas')", "importlib.import_module('pandas')"):
            self.assertFalse(check_static_imports(source, ["csv", "io"])[0])

    def test_soft_failure_needs_an_explicit_approved_waiver(self):
        soft = replace(self.store.constraints[0], id="C_SOFT", hard=False,
                       predicate="unsupported", source_id="soft-source")
        active = self.store.constraints + [soft]
        store = ConstraintStore(active, active)
        receipts, _ = self.executor.run(store, self.source)
        request = {"status": "complete", "artifact_digest": source_digest(self.source),
                   "claims": [c.id for c in store.constraints if c.hard]}
        decision = finish_gate(store, source_digest(self.source), self.executor.scope_for,
                               receipts, self.ledger, request)
        self.assertFalse(decision.accepted)
        waived = finish_gate(store, source_digest(self.source), self.executor.scope_for,
                             receipts, self.ledger, request,
                             approved_soft_waivers=frozenset({"C_SOFT"}))
        self.assertTrue(waived.accepted)

    def test_a_hard_constraint_cannot_be_waived_as_soft(self):
        request = {"status": "complete", "artifact_digest": source_digest(self.source),
                   "claims": [c.id for c in self.store.constraints]}
        decision = finish_gate(self.store, source_digest(self.source), self.executor.scope_for,
                               self.receipts, self.ledger, request,
                               approved_soft_waivers=frozenset({"C_DEP"}))
        self.assertFalse(decision.accepted)
        self.assertIn("invalid_soft_waiver", decision.reasons)

    def test_non_object_completion_request_is_rejected(self):
        decision = finish_gate(self.store, source_digest(self.source), self.executor.scope_for,
                               self.receipts, self.ledger, ["complete"])
        self.assertFalse(decision.accepted)


if __name__ == "__main__":
    unittest.main()
