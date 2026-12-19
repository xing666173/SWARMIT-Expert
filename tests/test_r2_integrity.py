"""Late output, merge lineage and handoff in disposable synthetic workflows."""

import copy
import hashlib
import json
import unittest
from pathlib import Path
from unittest.mock import patch

import bootstrap  # noqa: F401
import test_review_runtime
import test_runtime
from swarm_it import common, model, records, runtime
from swarm_it.common import SwarmError


class HandoffIntegrity(unittest.TestCase):
    def setUp(self):
        self.clock = test_review_runtime.Clock
        self.enterContext(patch.object(self.clock, "seconds", 0))
        self.enterContext(patch.object(common, "datetime", self.clock))
        self.flow = test_runtime.Workflow()
        self.addCleanup(self.flow.doCleanups)
        self.flow.setUp()
        self.flow.ready()
        self.cmd = self.flow.run_cmd

    def late_output(self):
        (order,) = self.cmd("reserve", "--slots", 1)["dispatch"]
        self.cmd("pause", "--reason", "unconfirmed dispatch")
        saved = Path(order["directory"]) / "checkpoint.txt"
        saved.write_bytes(b"late checkpoint")
        released = model.lookup(self.cmd("status"), order["key"])
        self.assertEqual(released["status"], "pending")
        self.assertEqual(released["current"], "Reservation released")
        if "released" in released:
            self.assertTrue(released["released"])
        return order["key"], saved

    def finish_upstream(self):
        for order in self.flow.dispatch(3):
            self.flow.finish(order)

    def select(self, key):
        self.cmd("select", key, "--reason", "compared all candidates")

    def merge(self, left, right, variant):
        args = ("--variant", variant, "--tool", "editor", "--reason", "combine strengths")
        return self.cmd("merge", left, right, *args)["key"]

    def test_revise_cannot_archive_an_unresolved_release(self):
        key, saved = self.late_output()
        plan = dict(json.loads(self.flow.plan.read_bytes()), version="V2")
        path = self.flow.project / "next.json"
        path.write_text(json.dumps(plan), encoding="utf-8")
        before = self.cmd("verify")
        with self.assertRaisesRegex(SwarmError, key):
            self.cmd("revise", path, "--reason", "new scope")
        self.assertEqual(before, self.cmd("verify"))
        self.cmd("stop", key, "--reason", "verified interrupted")
        self.cmd("revise", path, "--reason", "new scope")
        self.assertEqual(self.cmd("status")["phase"], "draft")
        self.assertEqual(saved.read_bytes(), b"late checkpoint")

    def test_unbind_requires_reconciliation_of_late_output(self):
        key, saved = self.late_output()
        before = self.cmd("verify")
        with self.assertRaisesRegex(SwarmError, key):
            self.cmd("unbind")
        self.assertEqual(before, self.cmd("verify"))
        self.cmd("stop", key, "--reason", "verified stopped")
        self.cmd("unbind")
        self.assertIsNone(self.flow.store.owner("alpha"))
        self.assertEqual(saved.read_bytes(), b"late checkpoint")

    def test_cancel_requires_reconciliation_of_late_output(self):
        key, saved = self.late_output()
        before = self.cmd("verify")
        with self.assertRaisesRegex(SwarmError, key):
            self.cmd("cancel", "--reason", "cancelled")
        self.assertEqual(before, self.cmd("verify"))
        self.cmd("stop", key, "--reason", "verified stopped")
        self.cmd("cancel", "--reason", "cancelled")
        self.cmd("unbind")
        self.assertEqual(self.cmd("status")["phase"], "cancelled")
        self.assertEqual(saved.read_bytes(), b"late checkpoint")

    def test_unrelated_release_does_not_hold_up_other_rework(self):
        self.flow.finish(self.flow.dispatch()[0])
        key, saved = self.late_output()
        self.assertEqual(key, "P02-A-1")
        self.cmd("resume", "--evidence", "other branches can continue")
        self.flow.finish(self.flow.dispatch()[0])
        self.select("P01-A-1")
        self.cmd("rework", "P01", "--reason", "independent revision")
        self.assertIn("P01-A-2", self.cmd("watch")["ready"])
        remaining = model.lookup(self.cmd("status"), key)
        self.assertEqual(remaining["current"], "Reservation released")
        if "released" in remaining:
            self.assertTrue(remaining["released"])
        self.assertEqual(saved.read_bytes(), b"late checkpoint")

    def test_rework_does_not_discard_a_late_downstream_checkpoint(self):
        self.finish_upstream()
        self.select("P01-A-1")
        self.select("P02-A-1")
        key, saved = self.late_output()
        self.cmd("resume", "--evidence", "other branches can continue")
        before = self.cmd("verify")
        with self.assertRaisesRegex(SwarmError, key):
            self.cmd("rework", "P01", "--reason", "new evidence")
        self.assertEqual(before, self.cmd("verify"))
        self.cmd("stop", key, "--reason", "verified stopped")
        self.cmd("rework", "P01", "--reason", "new evidence")
        current = self.cmd("status")
        self.assertEqual(current["selected"], {"P02": "P02-A-1"})
        self.assertEqual(model.lookup(current, "P03-A-2")["replaces"], key)
        self.assertEqual(saved.read_bytes(), b"late checkpoint")

    def test_failed_merge_source_keeps_late_descendant_until_stop(self):
        self.finish_upstream()
        c = self.merge("P01-A-1", "P01-B-1", "C")
        self.flow.finish(self.flow.dispatch()[0])
        d = self.merge(c, "P01-B-1", "D")
        key, saved = self.late_output()
        self.assertEqual(key, d)
        self.cmd("resume", "--evidence", "verify sources")
        self.cmd("review", "P01-A-1", "fail", "--evidence", "failed on recheck")
        state = self.cmd("status")
        self.assertEqual(model.lookup(state, c)["status"], "superseded")
        self.assertEqual(model.lookup(state, d).get("invalid_source"), "P01-A-1")
        with self.assertRaises(SwarmError):
            self.select("P01-B-1")
        self.cmd("stop", d, "--reason", "verified editor stopped")
        self.assertEqual(model.lookup(self.cmd("status"), d)["status"], "superseded")
        self.select("P01-B-1")
        self.assertEqual(saved.read_bytes(), b"late checkpoint")

    def test_interrupted_delivery_rework_preserves_sources_and_custom_inventory(self):
        self.finish_upstream()
        c = self.merge("P01-A-1", "P01-B-1", "C")
        self.flow.finish(self.flow.dispatch()[0])
        d = self.merge(c, "P01-B-1", "D")
        self.flow.finish(self.flow.dispatch()[0])
        self.select(d)
        self.select("P02-A-1")
        self.flow.finish(self.flow.dispatch()[0])
        self.select("P03-A-1")
        old = self.cmd("integrate")
        output = self.flow.home / old["directory"] / "_final" / "review.txt"
        output.parent.mkdir()
        output.write_bytes(b"original report")
        digest = hashlib.sha256(output.read_bytes()).hexdigest()
        self.cmd("assemble", "--file", "_final/review.txt", "--evidence", "original")
        self.cmd("accept", "R1", "--evidence", "first review")
        self.clock.seconds += runtime.FRESH_SECONDS + 1
        self.flow.fire("Interrupt")
        with self.assertRaises(SwarmError):
            self.cmd("resume", "--evidence", "requires recheck")
        self.flow.credentials()
        self.cmd("resume", "--evidence", "rechecked")
        self.assertEqual(self.cmd("status")["phase"], "integrating")
        self.cmd("rework", "P01", "--reason", "new evidence")
        self.assertEqual(self.cmd("status")["acceptance"], {})
        (replacement,) = self.flow.dispatch()
        self.assertEqual(replacement["previous_sources_for_reference_only"], [c, "P01-B-1"])
        self.assertEqual(replacement["sources"], [])
        self.flow.finish(replacement)
        self.select(replacement["key"])
        (downstream,) = self.flow.dispatch()
        self.flow.finish(downstream)
        self.select(downstream["key"])
        release = self.cmd("integrate")
        self.assertNotEqual(old["directory"], release["directory"])
        for req in ("R1", "R2"):
            self.cmd("accept", req, "--evidence", "fresh review")
        self.cmd("deliver", "--evidence", "checked replacement")
        self.assertEqual(output.read_bytes(), b"original report")
        progress = self.flow.home / "progress.md"
        progress.unlink()
        self.cmd("recover", "--preserve")
        self.assertIn(digest, progress.read_text("utf-8"))
        self.assertEqual(self.cmd("status")["phase"], "delivered")
        self.assertEqual(self.cmd("watch")["checks"], [])

    def test_blank_confirmation_cannot_mutate_previous_gate_observation(self):
        initial = self.cmd("status")
        draft = model.initial("draft", initial["plan"], 3)
        draft["gates"].update(hooks="blocked", issues=["missing receipt"])
        before = copy.deepcopy(draft)
        with self.assertRaises(SwarmError):
            model.confirm(draft, records.plan_hash(draft["plan"]), " ")
        self.assertEqual(draft, before)
        model.confirm(draft, records.plan_hash(draft["plan"]), "approved")
        self.assertEqual(draft["gates"]["hooks"], "unknown")
