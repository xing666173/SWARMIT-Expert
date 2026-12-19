"""Offline regressions for overlapping rework, failed alternatives and final files."""

import copy
import unittest

import bootstrap  # noqa: F401
import test_quality
from swarm_it import model, quality, records, runtime
from swarm_it.common import SwarmError


class DeliveryRegression(unittest.TestCase):
    def setUp(self):
        self.flow = test_quality.QualityTests()
        self.addCleanup(self.flow.doCleanups)
        self.flow.setUp()
        self.home = self.flow.home
        self.s = self.flow.s

    def prepare_join(self, *, merge=True):
        """P03 compares two alternatives after consuming both P01 and P02."""
        task = self.flow.plan["tasks"][-1]
        task["variants"].append(dict(task["variants"][0], id="B"))
        self.flow.init_state()
        self.s = self.flow.s
        self.flow.upstream()
        self.flow.finish_ready()
        if merge:
            quality.merge(self.s, self.home, ["P03-A-1", "P03-B-1"], "C", "tool", "compare both")
            self.flow.finish_ready()

    def accept_all(self):
        for requirement in self.s["plan"]["requirements"]:
            quality.accept(self.s, self.home, requirement["id"], "checked")

    def test_overlapping_rework_keeps_the_merged_route_and_reference_only_history(self):
        self.prepare_join()
        self.flow.select("P03-C-1")
        release = quality.integrate(self.s, self.home)
        self.accept_all()
        quality.rework(self.s, "P01", "first input failed")
        (pending,) = model.current(self.s, "P03")
        quality.rework(self.s, "P02", "second input failed")
        current = model.current(self.s, "P03")
        self.assertEqual([row["variant"] for row in current], ["C"])
        self.assertEqual(current[0]["replaces"], pending["key"])
        self.assertEqual(current[0]["previous_sources"], ["P03-A-1", "P03-B-1"])
        self.assertEqual(current[0]["sources"], [])
        self.assertEqual(self.s["acceptance"], {})
        self.assertIsNone(self.s["integration"])
        self.assertTrue((self.home / release["directory"] / "P03/result.txt").is_file())
        with self.assertRaises(SwarmError):
            self.flow.select("P03-C-1")
        for row in self.flow.finish_ready():
            self.flow.select(row["key"])
        (rechecked,) = self.flow.finish_ready()
        self.assertEqual(rechecked["inputs"], {"P01": "P01-A-2", "P02": "P02-A-2"})
        self.flow.select(rechecked["key"])
        replacement = quality.integrate(self.s, self.home)
        self.assertNotEqual(replacement["directory"], release["directory"])
        self.accept_all()
        quality.deliver(self.s, self.home, "checked new inputs")

    def test_later_rework_after_retry_does_not_revive_the_rejected_route(self):
        self.prepare_join(merge=False)
        self.flow.select("P03-B-1")
        quality.rework(self.s, "P01", "first input failed")
        (first,) = self.flow.finish_ready()
        self.flow.select(first["key"])
        (failed,) = model.reserve(self.s, 3)
        self.flow.finish(failed, passed=False)
        retry = quality.retry(self.s, failed["key"], "retry selected B")
        quality.rework(self.s, "P02", "second input also needs review")
        group = model.current(self.s, "P03")
        self.assertEqual([r["variant"] for r in group], ["B"])
        self.assertEqual(group[0]["replaces"], retry["key"])
        self.assertEqual(group[0]["inputs"], {})
        self.assertEqual([r["task"] for r in model.available(self.s)[0]], ["P02"])

    def test_unselected_merge_is_not_reused_after_input_rework(self):
        self.prepare_join()
        quality.rework(self.s, "P01", "first input failed before choosing a result")
        self.assertCountEqual([r["variant"] for r in model.current(self.s, "P03")], ["A", "B"])
        self.assertEqual(model.lookup(self.s, "P03-C-1")["status"], "superseded")
        self.assertEqual(self.s["selected"], {"P02": "P02-A-1"})

    def test_selection_closes_retry_advice_without_losing_a_failed_review(self):
        for row in model.reserve(self.s, 3):
            self.flow.finish(row, passed=row["key"] != "P01-B-1")
        failed = model.lookup(self.s, "P01-B-1")
        review = failed["review"]
        self.flow.select("P01-A-1")
        self.assertEqual((failed["status"], failed["review"]), ("failed", review))
        self.assertIn("P01-A-1", failed["next"])
        self.assertNotIn("Rework or reassign", records.project(self.s)["progress.md"])
        with self.assertRaises(SwarmError):
            quality.retry(self.s, failed["key"], "late retry")

    def test_invalid_retry_reason_preserves_the_failed_round(self):
        row = model.reserve(self.s, 1)[0]
        self.flow.finish(row, passed=False)
        before = copy.deepcopy(self.s)
        with self.assertRaises(SwarmError):
            quality.retry(self.s, row["key"], " ")
        self.assertEqual(row["status"], "failed")
        self.assertEqual(self.s, before)
        self.assertEqual(quality.retry(self.s, row["key"], "new evidence")["replaces"], row["key"])

    def test_invalid_delivery_evidence_keeps_integration_open(self):
        self.flow.integrated()
        self.accept_all()
        before = copy.deepcopy(self.s)
        with self.assertRaises(SwarmError):
            quality.deliver(self.s, self.home, " ")
        self.assertEqual(self.s["phase"], "integrating")
        self.assertEqual(self.s, before)
        quality.deliver(self.s, self.home, "checked all requirements")
        self.assertEqual(self.s["phase"], "delivered")

    def test_custom_inventory_checks_before_registration_and_after_delivery(self):
        release = self.flow.integrated()
        folder = self.home / release["directory"]
        appendix = folder / "_final" / "attachment" / "verify records.txt"
        appendix.parent.mkdir(parents=True)
        appendix.write_bytes(b"first")
        with self.assertRaises(SwarmError):
            self.accept_all()
        self.assertEqual(self.s["acceptance"], {})
        paths = [r"_final\attachment\verify records.txt"]
        quality.assembled(self.s, self.home, paths, "complete")
        self.accept_all()
        appendix.write_bytes(b"later")
        with self.assertRaises(SwarmError):
            quality.deliver(self.s, self.home, "stale")
        quality.assembled(self.s, self.home, paths, "checked revision")
        self.assertEqual(self.s["acceptance"], {})
        self.accept_all()
        quality.deliver(self.s, self.home, "complete")
        self.assertEqual(runtime.advise(self.s, self.home)["checks"], [])
        (appendix.parent / "late.txt").write_bytes(b"new")
        self.assertTrue(runtime.advise(self.s, self.home)["checks"])
        self.assertEqual(self.s["phase"], "delivered")
