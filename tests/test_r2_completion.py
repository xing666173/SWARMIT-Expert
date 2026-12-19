"""Cross-check multi-generation merges against independent synthetic callbacks."""

from pathlib import Path
import unittest

import bootstrap  # noqa: F401
import test_runtime
from swarm_it import common, model, runtime


class MergeWave(unittest.TestCase):
    def setUp(self):
        self.flow = test_runtime.Workflow()
        self.addCleanup(self.flow.doCleanups)
        self.flow.setUp()
        self.flow.ready()
        self.cmd = self.flow.run_cmd
        self.fire = self.flow.fire
        for order in self.flow.dispatch(3):
            self.flow.finish(order)
        self.merge("P01-A-1", "P01-B-1", "C")
        self.flow.finish(self.flow.dispatch()[0])
        self.merged = self.merge("P01-C-1", "P01-B-1", "D")
        self.cmd("reserve", "--slots", 1)
        self.independent = "P02-A-2"

    def merge(self, left, right, variant):
        args = ("--variant", variant, "--tool", "editor", "--reason", "combine verified drafts")
        return self.cmd("merge", left, right, *args)["key"]

    def reserve_retry(self):
        self.cmd("review", "P02-A-1", "fail", "--evidence", "recheck independent branch")
        self.cmd("retry", "P02-A-1", "--reason", "refresh appendix")
        (order,) = self.cmd("reserve", "--slots", 1)["dispatch"]
        self.assertEqual(order["key"], self.independent)
        return order

    def invalidate(self):
        self.cmd("review", "P01-A-1", "fail", "--evidence", "first source failed on recheck")
        self.assertEqual(self.row("P01-C-1")["status"], "superseded")
        self.assertEqual(self.row(self.merged)["invalid_source"], "P01-A-1")

    def grant(self):
        reply = self.fire("PreToolUse", tool_name="collaboration.spawn_agent")
        self.assertNotIn("permissionDecision", reply["hookSpecificOutput"])
        return self.flow.store.read("alpha")["seq"]

    def token(self, worker):
        return self.cmd("identify", as_child=worker)["subject"]

    def start(self, key, worker):
        self.cmd("start", key, "/root/" + worker, "--subject", self.token(worker))

    def row(self, key):
        return model.lookup(self.flow.store.read("alpha"), key)

    def missing(self):
        store = self.flow.store
        return {r["key"] for r in runtime.missing_stops(store.read("alpha"), store.receipts("alpha"))}


class CompletionTests(MergeWave):
    def test_unbound_invalidated_merge_does_not_hide_reversed_launch_or_excuse_missing_stop(self):
        order = self.reserve_retry()
        grants = {self.grant(), self.grant()}
        for worker in (self.independent, self.merged):
            self.fire("SubagentStart", child=worker)
        self.invalidate()
        checks = {p.get("key"): p["action"] for p in self.cmd("watch")["checks"]}
        self.assertIn("valid threads in the batch", checks[self.merged])
        before = self.flow.store.read("alpha")
        with self.assertRaises(common.SwarmError):
            self.start(self.merged, self.merged)
        self.assertEqual(self.flow.store.read("alpha"), before)
        self.cmd("capacity", 1, "--evidence", "no new grants")
        self.start(self.independent, self.independent)
        waiting, active = self.row(self.merged), self.row(self.independent)
        self.assertEqual((waiting["status"], active["status"]), ("reserved", "running"))
        self.assertEqual({r["dispatch_seq"] for r in (waiting, active)}, grants)
        for row in (waiting, active):
            self.assertEqual(row["launch_seen"], self.token(row["key"]))
            self.assertLess(row["reserved_seq"], row["dispatch_seq"])
            self.assertLessEqual(row["dispatch_seq"], row["launch_seq"])
        self.fire("SubagentStop", child=self.merged)
        self.cmd("stop", self.merged, "--reason", "invalid editor stopped")
        self.assertEqual(self.row(self.merged)["status"], "superseded")
        self.assertEqual(self.missing(), {self.independent})
        self.assertFalse(self.row(self.independent).get("host_stopped"))
        self.flow.finish(order)
        self.assertFalse(self.missing())
        self.cmd("select", "P01-B-1", "--reason", "valid fallback")
        self.cmd("select", self.independent, "--reason", "checked fresh appendix")
        (downstream,) = self.flow.dispatch()
        self.flow.finish(downstream)
        self.cmd("select", downstream["key"], "--reason", "checked dependency versions")
        release = self.cmd("integrate")
        for req in ("R1", "R2"):
            self.cmd("accept", req, "--evidence", "checked current release")
        self.cmd("deliver", "--evidence", "only verified inputs")
        self.assertEqual(release["sources"]["P01"], "P01-B-1")
        self.assertEqual(self.cmd("status")["phase"], "delivered")

    def test_early_launch_retains_its_original_permit_and_stop(self):
        self.reserve_retry()
        first = self.grant()
        self.fire("SubagentStart", child=self.independent)
        self.fire("SubagentStop", child=self.independent)
        second = self.grant()
        self.fire("SubagentStart", child=self.merged)
        self.invalidate()
        self.start(self.independent, self.independent)
        self.assertEqual(self.row(self.independent)["dispatch_seq"], first)
        self.assertEqual(self.row(self.merged)["dispatch_seq"], second)
        self.assertTrue(self.row(self.independent).get("host_stopped"))
        self.assertFalse(self.missing())

    def test_only_grant_follows_valid_worker_without_freeing_invalidated_slot(self):
        self.reserve_retry()
        permit = self.grant()
        self.fire("SubagentStart", child=self.independent)
        self.invalidate()
        self.start(self.independent, self.independent)
        self.assertEqual(self.row(self.independent)["dispatch_seq"], permit)
        pending = self.row(self.merged)
        self.assertEqual(pending["status"], "reserved")
        self.assertNotIn("permitted", pending)
        self.assertNotIn("launch_seen", pending)
        self.assertEqual(self.missing(), {self.independent})
        self.cmd("capacity", 1, "--evidence", "both slots still count")
        self.assertEqual(self.row(self.merged)["status"], "reserved")
        self.cmd("stop", self.merged, "--reason", "editor never launched")
        self.assertEqual(self.row(self.merged)["status"], "superseded")

    def test_older_callback_cannot_authorize_a_later_independent_reservation(self):
        self.grant()
        self.fire("SubagentStart", child=self.merged)
        self.reserve_retry()
        fresh = self.grant()
        self.fire("SubagentStart", child=self.independent)
        self.invalidate()
        before = self.flow.store.read("alpha")
        with self.assertRaises(common.SwarmError):
            self.start(self.independent, self.merged)
        self.assertEqual(self.flow.store.read("alpha"), before)
        self.start(self.independent, self.independent)
        self.assertEqual(self.row(self.independent)["dispatch_seq"], fresh)

    def test_later_permit_cannot_be_transferred_to_invalidated_merge(self):
        self.reserve_retry()
        first = self.grant()
        self.fire("SubagentStart", child=self.merged)
        self.invalidate()
        second = self.grant()
        self.fire("SubagentStart", child=self.independent)
        before = self.flow.store.read("alpha")
        with self.assertRaises(common.SwarmError):
            self.start(self.independent, self.merged)
        self.assertEqual(self.flow.store.read("alpha"), before)
        self.start(self.independent, self.independent)
        self.assertEqual(self.row(self.independent)["dispatch_seq"], second)
        self.assertEqual(self.row(self.merged)["dispatch_seq"], first)

    def test_stop_before_identity_confirmation_needs_verified_replacement(self):
        order = self.reserve_retry()
        self.grant()
        self.grant()
        self.fire("SubagentStart", child=self.independent)
        self.fire("SubagentStart", child=self.merged)
        self.invalidate()
        self.fire("SubagentStop", child=self.merged)
        self.cmd("stop", self.merged, "--reason", "editor stopped before identification")
        before = self.flow.store.read("alpha")
        with self.assertRaisesRegex(common.SwarmError, "stop.*retry"):
            self.start(self.independent, self.independent)
        with self.assertRaises(common.SwarmError):
            self.cmd("retry", self.independent, "--reason", "still unverified")
        self.assertEqual(self.flow.store.read("alpha"), before)
        saved = Path(order["directory"]) / "progress.txt"
        saved.write_bytes(b"partial work")
        self.fire("SubagentStop", child=self.independent)
        self.cmd("stop", self.independent, "--reason", "independent worker confirmed stopped")
        self.cmd("retry", self.independent, "--reason", "new identity")
        (fresh,) = self.flow.dispatch()
        self.assertEqual(fresh["key"], "P02-A-3")
        self.assertNotEqual(fresh["directory"], order["directory"])
        self.assertEqual(saved.read_bytes(), b"partial work")
        self.assertEqual(self.missing(), {fresh["key"]})

    def test_checkpoint_predating_other_grant_keeps_its_exclusion(self):
        order = self.reserve_retry()
        note = Path(order["directory"]) / "late.txt"
        note.write_bytes(b"unverified")
        self.grant()
        self.fire("SubagentStart", child=self.merged)
        note.rename(self.flow.project / "late.txt")
        self.grant()
        self.fire("SubagentStart", child=self.independent)
        self.invalidate()
        before = self.flow.store.read("alpha")
        with self.assertRaises(common.SwarmError):
            self.start(self.independent, self.merged)
        self.assertEqual(self.flow.store.read("alpha"), before)
        self.start(self.independent, self.independent)
