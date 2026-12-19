"""Failure windows across controller calls. Host events are synthetic.

The shared Workflow fixture uses a temporary project, real SQLite transactions,
real files and a loopback dashboard. No installed hooks or trust settings change.
"""

import json
from pathlib import Path
import unittest
from unittest.mock import patch

import bootstrap  # noqa: F401 - add the local skill package to sys.path
import test_runtime
from swarm_it import records, runtime, store
from swarm_it.common import SwarmError


class RecoveryWindows(unittest.TestCase):
    def setUp(self):
        # Compose the existing fixture without rediscovering its tests here.
        self.flow = test_runtime.Workflow()
        self.addCleanup(self.flow.doCleanups)
        self.flow.setUp()
        self.flow.ready()
        self.cmd = self.flow.run_cmd

    def rows(self):
        return {row["key"]: row for row in self.cmd("status")["rows"]}

    def submit_before_stop(self, order, worker):
        key = order["key"]
        self.flow.accept_inputs(order, worker)
        (Path(order["directory"]) / "result.txt").write_bytes(key.encode("ascii"))
        self.cmd(
            "report",
            key,
            "--current",
            "complete",
            "--next",
            "submit",
            "--done",
            len(order["checks"]),
            as_child=worker,
        )
        self.cmd("submit", key, "--file", "result.txt", "--evidence", "checked", as_child=worker)

    def review_before_stop(self, order, worker, verdict):
        self.submit_before_stop(order, worker)
        key = order["key"]
        self.cmd("review", key, verdict, "--evidence", "checked before worker stopped")

    def revision(self):
        plan = json.loads(self.flow.plan.read_bytes())
        plan["version"] = "V2"
        path = self.flow.project / "replacement.json"
        path.write_text(json.dumps(plan), encoding="utf-8")
        return self.cmd("revise", path, "--reason", "changed scope")

    def test_held_worker_must_stop_before_archiving_plan(self):
        (order,) = self.flow.dispatch()
        key = order["key"]
        self.cmd("pause", "--reason", "scope change")
        self.cmd("report", key, "--current", "paused", "--next", "wait", "--hold", as_child=key)
        with self.assertRaisesRegex(SwarmError, "SubagentStop"):
            self.revision()
        self.assertEqual(self.rows()[key]["status"], "paused")
        self.flow.fire("SubagentStop", child=key)
        self.assertEqual(self.revision()["phase"], "draft")

    def test_unreviewed_submission_cannot_lose_stop_by_revision_cancel_or_reuse(self):
        (order,) = self.flow.dispatch()
        worker = order["key"]
        self.submit_before_stop(order, worker)
        for action in [
            self.revision,
            lambda: self.cmd("unbind"),
            lambda: self.cmd("cancel", "--reason", "end"),
        ]:
            with self.assertRaisesRegex(SwarmError, "SubagentStop"):
                action()
        (other,) = self.cmd("reserve", "--slots", 1)["dispatch"]
        token = self.cmd("identify", as_child=worker)["subject"]
        with self.assertRaisesRegex(SwarmError, "SubagentStop"):
            self.cmd("start", other["key"], "/root/" + worker, "--subject", token)
        self.flow.fire("SubagentStop", child=worker)
        self.flow.fire("PreToolUse", tool_name="collaboration.followup_task")
        self.cmd("start", other["key"], "/root/" + worker, "--subject", token)
        self.assertEqual(self.rows()[other["key"]]["status"], "running")

    def test_cancel_requires_per_worker_evidence_without_faking_receipts(self):
        orders = self.flow.dispatch(2)
        for order in orders:
            self.review_before_stop(order, order["key"], "pass")
        unresolved = orders[0]["key"]
        cmd = ["cancel", "--reason", "user withdrew", "--stop-evidence", unresolved, "host process closed"]
        with self.assertRaisesRegex(SwarmError, "SubagentStop"):
            self.cmd(*cmd)
        self.assertEqual(self.cmd("status")["phase"], "active")
        self.flow.fire("SubagentStop", child=orders[1]["key"])
        for extras in [
            cmd[-3:],
            ["--stop-evidence", "wrong", "unknown"],
            ["--stop-evidence", orders[1]["key"], "real stop"],
        ]:
            with self.assertRaises(SwarmError):
                self.cmd(*cmd, *extras)
        self.cmd(*cmd)
        self.assertEqual(self.cmd("status")["phase"], "cancelled")
        self.assertIn("host process closed", (self.flow.home / "progress.md").read_text("utf-8"))
        self.assertEqual(len([r for r in self.cmd("receipts") if r["event"] == "SubagentStop"]), 1)
        self.cmd("unbind")

    def test_stopped_worker_can_be_replaced_but_not_reused_without_receipt(self):
        (order,) = self.flow.dispatch()
        worker = order["key"]
        self.cmd("stop", worker, "--reason", "host interrupted")
        self.cmd("retry", worker, "--reason", "assign a new thread")
        (other,) = self.cmd("reserve", "--slots", 1)["dispatch"]
        token = self.cmd("identify", as_child=worker)["subject"]
        with self.assertRaisesRegex(SwarmError, "SubagentStop"):
            self.cmd("start", other["key"], "/root/" + worker, "--subject", token)
        self.flow.fire("PreToolUse", tool_name="spawn_agent")
        self.flow.fire("SubagentStart", child="replacement")
        self.cmd("start", other["key"], "/root/new", "--subject", store.principal("replacement")[:16])
        self.assertEqual(self.rows()[other["key"]]["status"], "running")

    def require_final_stop(self, worker):
        self.cmd("integrate")
        for requirement in ("R1", "R2"):
            self.cmd("accept", requirement, "--evidence", "checked integrated files")
        with self.assertRaisesRegex(SwarmError, "SubagentStop"):
            self.cmd("deliver", "--evidence", "worker has not stopped")
        self.flow.fire("SubagentStop", child=worker)
        self.cmd("resume", "--evidence", "worker stopped and files checked")
        self.cmd("deliver", "--evidence", "all workers accounted for")
        self.assertEqual(self.cmd("status")["phase"], "delivered")

    def test_failed_candidate_needs_a_stop_receipt_before_delivery(self):
        first, independent, second = self.flow.dispatch(3)
        self.flow.finish(first)
        self.flow.finish(independent)
        self.review_before_stop(second, second["key"], "fail")
        for order in (first, independent):
            self.cmd("select", order["key"], "--reason", "passed review")
        (downstream,) = self.flow.dispatch()
        self.flow.finish(downstream)
        self.cmd("select", downstream["key"], "--reason", "checked against chosen files")
        self.require_final_stop(second["key"])

    def test_delayed_previous_stop_does_not_complete_a_followup(self):
        first, independent, second = self.flow.dispatch(3)
        worker = first["key"]
        self.flow.finish(independent)
        self.flow.finish(second)
        self.review_before_stop(first, worker, "pass")
        for order in (first, independent):
            self.cmd("select", order["key"], "--reason", "passed review")
        (downstream,) = self.cmd("reserve", "--slots", 1)["dispatch"]
        # The previous turn ends after reservation but before actual reuse.
        self.flow.fire("SubagentStop", child=worker)
        permit = self.flow.fire("PreToolUse", tool_name="collaboration.followup_task")
        self.assertNotIn("permissionDecision", permit["hookSpecificOutput"])
        token = self.cmd("identify", as_child=worker)["subject"]
        self.cmd("start", downstream["key"], "/root/" + worker, "--subject", token)
        self.review_before_stop(downstream, worker, "pass")
        self.cmd("select", downstream["key"], "--reason", "checked against chosen files")
        self.require_final_stop(worker)

    def test_interrupted_delivery_is_hidden_until_all_projections_are_current(self):
        first, independent, second = self.flow.dispatch(3)
        for order in (first, independent, second):
            self.flow.finish(order)
        for order in (first, independent):
            self.cmd("select", order["key"], "--reason", "passed review")
        (downstream,) = self.flow.dispatch()
        self.flow.finish(downstream)
        self.cmd("select", downstream["key"], "--reason", "checked downstream")
        release = self.cmd("integrate")
        for requirement in ("R1", "R2"):
            self.cmd("accept", requirement, "--evidence", "checked integrated files")

        write = store.atomic
        blocked = self.flow.home / "progress.md"

        def locked(path, data, **options):
            if path == blocked:
                raise PermissionError("simulated sharing violation")
            return write(path, data, **options)

        with patch.object(store, "atomic", side_effect=locked):
            with self.assertRaises(PermissionError):
                self.cmd("deliver", "--evidence", "checked before interruption")
            committed = self.flow.store.read("alpha")
            self.assertEqual(committed["phase"], "delivered")
            projected = records.project(committed)
            matching = {
                name
                for name, value in projected.items()
                if (self.flow.home / name).read_bytes() == value.encode("utf-8")
            }
            self.assertTrue(matching)
            self.assertLess(matching, set(records.NAMES))
            with self.assertRaisesRegex(SwarmError, "verify"):
                runtime.snapshot(self.flow.store, "alpha", online=True)
            with self.assertRaisesRegex(SwarmError, "verify"):
                self.cmd("status")

        verified = self.cmd("verify")
        self.assertEqual(verified["seq"], committed["seq"])
        self.assertEqual(set(verified["verified"]), set(records.NAMES))
        restored = runtime.snapshot(self.flow.store, "alpha", online=True)
        self.assertEqual(restored["phase"], "delivered")
        self.assertEqual(restored["integration"], release)
        self.assertEqual(sum(e["kind"] == "deliver" for e in restored["events"]), 1)

    def test_stopped_planned_candidate_requires_a_new_round(self):
        first, independent = self.flow.dispatch(2)
        (missing,) = self.cmd("reserve", "--slots", 1)["dispatch"]
        self.cmd("stop", missing["key"], "--reason", "launch failed")
        self.flow.finish(first)
        self.flow.finish(independent)
        self.cmd("select", independent["key"], "--reason", "checked independently")
        with self.assertRaises(SwarmError):
            self.cmd("select", first["key"], "--reason", "only submitted candidate")
        self.assertNotIn(first["key"], self.cmd("status")["selected"].values())

        new = self.cmd("retry", missing["key"], "--reason", "worker available")
        (second,) = self.flow.dispatch()
        self.assertEqual(second["key"], new["key"])
        self.flow.finish(second)
        self.cmd("review", second["key"], "fail", "--evidence", "format failed on recheck")
        self.cmd("select", first["key"], "--reason", "only candidate meeting format")
        self.assertEqual(self.cmd("status")["selected"]["P01"], first["key"])

    def test_pause_in_launch_window_separates_uncertain_from_unused_slots(self):
        launch, written, unused = self.cmd("reserve", "--slots", 3)["dispatch"]
        permit = self.flow.fire("PreToolUse", tool_name="collaboration.spawn_agent")
        self.assertNotIn("permissionDecision", permit["hookSpecificOutput"])
        self.flow.fire("SubagentStart", child=launch["key"])
        draft = Path(written["directory"]) / "draft.txt"
        draft.write_bytes(b"unregistered work")
        self.cmd("pause", "--reason", "interrupted before registration")
        rows = self.rows()
        self.assertEqual(rows[launch["key"]]["status"], "reserved")
        self.assertEqual(rows[written["key"]]["status"], "reserved")
        self.assertEqual(rows[unused["key"]]["status"], "pending")
        with self.assertRaises(SwarmError):
            self.cmd("resume", "--evidence", "launch not reconciled")

        self.flow.fire("SubagentStop", child=launch["key"])
        for order in (launch, written):
            self.cmd("stop", order["key"], "--reason", "confirmed no active worker")
        self.cmd("resume", "--evidence", "checked interrupted work")
        fresh = {
            self.cmd("retry", order["key"], "--reason", "preserve old files")["key"]
            for order in (launch, written)
        }
        next_wave = self.cmd("reserve", "--slots", 3)["dispatch"]
        self.assertEqual({order["key"] for order in next_wave}, fresh | {unused["key"]})
        self.assertTrue(all(not any(Path(order["directory"]).iterdir()) for order in next_wave))
        self.assertEqual(draft.read_bytes(), b"unregistered work")

    def plan_merge(self):
        first, independent, second = self.flow.dispatch(3)
        for order in (first, independent, second):
            self.flow.finish(order)
        merged = self.cmd(
            "merge",
            first["key"],
            second["key"],
            "--variant",
            "C",
            "--tool",
            "combine",
            "--reason",
            "complementary",
        )["key"]
        return first, independent, second, merged

    def test_failed_source_retires_unstarted_merge_without_blocking_retry(self):
        first, _, second, merged = self.plan_merge()
        (Path(first["directory"]) / "a.txt").write_bytes(b"source drift")
        self.cmd("review", first["key"], "fail", "--evidence", "digest changed")
        new = self.cmd("retry", first["key"], "--reason", "regenerate source")
        (replacement,) = self.flow.dispatch()
        self.assertEqual(replacement["key"], new["key"])
        archived = self.rows()[merged]
        self.assertEqual(archived["status"], "superseded")
        self.assertEqual(archived["sources"], [first["key"], second["key"]])
        self.flow.finish(replacement)
        self.cmd("select", second["key"], "--reason", "best after re-evaluation")
        self.assertEqual(self.cmd("status")["selected"]["P01"], second["key"])

    def test_bad_merge_input_does_not_roll_back_an_independent_dispatch(self):
        first, independent, _, merged = self.plan_merge()
        self.cmd("review", independent["key"], "fail", "--evidence", "needs updated proof")
        retry = self.cmd("retry", independent["key"], "--reason", "collect new evidence")
        (Path(first["directory"]) / "a.txt").write_bytes(b"source drift")
        self.assertEqual(self.cmd("watch")["ready"], [retry["key"]])
        result = self.cmd("reserve", "--slots", 3)
        self.assertEqual([r["key"] for r in result["dispatch"]], [retry["key"]])
        self.assertIn(merged, result["blocked"])
        self.assertEqual(self.rows()[merged]["status"], "pending")

    def test_stopping_inflight_merge_retires_it_when_its_source_failed(self):
        first, _, second, merged = self.plan_merge()
        (order,) = self.flow.dispatch()
        self.assertEqual(order["key"], merged)
        (Path(first["directory"]) / "a.txt").write_bytes(b"source drift")
        self.cmd("review", first["key"], "fail", "--evidence", "source changed")
        self.flow.fire("SubagentStop", child=merged)
        self.cmd("stop", merged, "--reason", "invalid inputs, worker stopped")
        self.assertEqual(self.rows()[merged]["status"], "superseded")
        self.cmd("select", second["key"], "--reason", "remaining verified option")
        self.assertEqual(self.cmd("status")["selected"]["P01"], second["key"])

    def test_drift_in_archived_merge_source_blocks_downstream_dispatch(self):
        first, independent, _, merged = self.plan_merge()
        (order,) = self.flow.dispatch()
        self.flow.finish(order)
        for key in (merged, independent["key"]):
            self.cmd("select", key, "--reason", "checked combined output")
        source = Path(first["directory"]) / "a.txt"
        original = source.read_bytes()
        source.write_bytes(b"source drift")
        self.assertEqual(self.rows()[first["key"]]["status"], "rejected")
        advice = self.cmd("watch")
        self.assertNotIn("P03-A-1", advice["ready"])
        self.assertIn("P03-A-1", {item.get("key") for item in advice["checks"]})
        with self.assertRaises(SwarmError):
            self.cmd("reserve", "--slots", 1)
        self.assertEqual(self.rows()["P03-A-1"]["status"], "pending")
        source.write_bytes(original)
        (downstream,) = self.cmd("reserve", "--slots", 1)["dispatch"]
        self.assertEqual(downstream["key"], "P03-A-1")

    def interrupt_compaction(self):
        self.flow.fire("PreCompact", trigger="manual")
        self.flow.fire("Interrupt")
        self.flow.credentials()
        self.assertFalse(self.cmd("preflight")["ok"])
        with self.assertRaises(SwarmError):
            self.cmd("resume", "--evidence", "no post-compaction receipt")

    def test_interrupted_compaction_needs_new_owner_and_fresh_evidence(self):
        self.interrupt_compaction()
        self.flow.actor = "new-owner"
        self.cmd("bind", "--takeover", "--evidence", "old session terminated")
        self.assertFalse(self.cmd("preflight")["ok"])
        self.flow.credentials()
        self.cmd("resume", "--evidence", "new owner rechecked records")
        self.assertEqual(self.cmd("status")["phase"], "active")
        self.assertNotIn("PostCompact", {r["event"] for r in self.cmd("receipts")})

    def test_unbind_and_rebind_cannot_clear_same_thread_compaction_gap(self):
        self.interrupt_compaction()
        with self.assertRaisesRegex(SwarmError, "Compaction checkpoint"):
            self.cmd("unbind")
        with self.assertRaises(SwarmError):
            self.cmd("bind", "--takeover", "--evidence", "same thread")
        self.assertEqual(self.cmd("status")["phase"], "paused")

    def test_interrupted_compaction_can_retry_on_same_thread(self):
        self.interrupt_compaction()
        self.flow.fire("PreCompact", trigger="manual")
        self.flow.fire("PostCompact", trigger="manual")
        self.flow.fire("SessionStart", source="compact")
        self.flow.credentials()
        self.cmd("resume", "--evidence", "complete cycle and records checked")
        self.assertEqual(self.cmd("status")["phase"], "active")
        receipts = {r["event"]: r["count"] for r in self.cmd("receipts")}
        self.assertEqual((receipts["PreCompact"], receipts["PostCompact"]), (2, 1))
