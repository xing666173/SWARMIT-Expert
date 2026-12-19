"""Round 2. Real loopback connections, temporary files and a synthetic workflow."""

import json
from pathlib import Path
import unittest
from unittest.mock import patch

import bootstrap  # noqa: F401
import test_runtime
from swarm_it import board, runtime
from swarm_it.common import SwarmError


class ControlTests(unittest.TestCase):
    def fixture(self):
        flow = test_runtime.Workflow()
        self.addCleanup(flow.doCleanups)
        flow.setUp()
        flow.ready()
        return flow

    def setUp(self):
        self.flow = self.fixture()
        self.cmd = self.flow.run_cmd
        self.marker = self.flow.home / "board.url"

    def test_watch_refreshes_board_health_without_state_write(self):
        before = self.cmd("verify")["seq"]
        self.assertTrue(self.cmd("watch")["ready"])
        marker = self.marker.read_bytes()
        self.marker.unlink()
        self.assertFalse(self.cmd("status")["gates"]["board"])
        offline = self.cmd("watch")
        self.assertFalse(offline["ready"])
        self.assertTrue(offline["dependency_ready"])
        self.assertIn("board", str(offline["gate_issues"]))
        self.marker.write_bytes(marker)
        self.assertTrue(self.cmd("watch")["ready"])
        self.assertEqual(self.cmd("verify")["seq"], before)

    def test_same_run_name_in_separate_projects_is_not_the_same_board(self):
        other = self.fixture()
        saved = self.marker.read_bytes()
        self.assertIsNotNone(board.live_url(self.flow.home, "alpha"))
        self.marker.write_bytes((other.home / "board.url").read_bytes())
        self.assertFalse(self.cmd("status")["gates"]["board"])
        self.assertFalse(self.cmd("watch")["ready"])
        self.assertFalse(self.cmd("preflight")["ok"])
        with self.assertRaises(SwarmError):
            self.cmd("board", "url")
        self.assertIsNotNone(board.live_url(other.home, "alpha"))
        self.marker.write_bytes(saved)
        self.assertTrue(self.cmd("preflight")["ok"])

    def test_large_public_history_does_not_look_like_an_offline_viewer(self):
        state = {"id": "alpha", "seq": 10, "rows": [], "history": "x" * (16 * 1024 * 1024)}
        with patch.object(runtime, "snapshot", return_value=state):
            self.assertTrue(board.live_url(self.flow.home, "alpha"))
            self.assertFalse(board.live_url(self.flow.home, "another"))
        with patch.object(runtime, "snapshot", side_effect=OSError("busy")):
            self.assertFalse(board.live_url(self.flow.home, "alpha"))

    def test_stale_board_stop_preserves_current_viewer(self):
        before = self.cmd("verify")["seq"]
        saved = self.marker.read_bytes()
        self.cmd("finding", "inspection", "newer control version")
        with self.assertRaisesRegex(SwarmError, "State has changed"):
            self.cmd("--expect", before, "board", "stop")
        self.assertEqual(self.marker.read_bytes(), saved)
        self.assertIsNotNone(board.live_url(self.flow.home, "alpha"))
        self.assertTrue(self.cmd("--expect", before + 1, "board", "stop")["stopped"])

    def test_old_plan_audit_cannot_edit_archived_history(self):
        (job,) = self.flow.dispatch()
        self.flow.finish(job)
        source = json.loads(self.flow.plan.read_bytes())
        source["version"] = "second"
        revised = self.flow.project / "new-plan.json"
        revised.write_text(json.dumps(source), encoding="utf8")
        self.cmd("revise", revised, "--reason", "approved scope needs more work")
        before = self.cmd("verify")
        with self.assertRaises(SwarmError):
            self.cmd("audit", job["key"], "--evidence", "late observation")
        self.assertEqual(before, self.cmd("verify"))

    def test_superseded_attempt_cannot_acquire_new_evidence(self):
        (job,) = self.flow.dispatch()
        self.flow.finish(job)
        self.cmd("review", job["key"], "fail", "--evidence", "failed on recheck")
        self.cmd("retry", job["key"], "--reason", "new attempt")
        before = self.cmd("verify")
        with self.assertRaises(SwarmError):
            self.cmd("audit", job["key"], "--evidence", "new claim on old output")
        self.assertEqual(before, self.cmd("verify"))

    def test_blockage_and_unacknowledged_correction_remain_visible_together(self):
        (job,) = self.flow.dispatch()
        key = job["key"]
        self.cmd("correct", key, "--instruction", "verify sample size")
        args = ("report", key, "--current", "reading", "--next", "retest", "--blocker", "missing input")
        self.cmd(*args, as_child=key)
        checks = [c["action"] for c in self.cmd("watch")["checks"] if c.get("key") == key]
        self.assertIn("Resolve blocker", checks)
        self.assertTrue(any("Correction acknowledgment" in value for value in checks))
        self.cmd(*args, "--ack-id", "C1", "--ack", "will count", as_child=key)
        checks = [c["action"] for c in self.cmd("watch")["checks"] if c.get("key") == key]
        self.assertIn("Resolve blocker", checks)
        self.assertFalse(any("Correction acknowledgment" in value for value in checks))

    def test_cancelled_run_has_no_delegation_or_recovery_suggestions(self):
        self.cmd("cancel", "--reason", "no longer needed")
        result = self.cmd("watch")
        self.assertEqual(result["phase"], "cancelled")
        self.assertEqual(result["ready"], [])
        self.assertEqual(result["checks"], [])
        self.assertEqual(result["gate_issues"], [])

    def test_integration_and_completed_tasks_do_not_ask_for_confirmation(self):
        a, side, b = self.flow.dispatch(3)
        for job in (a, side, b):
            self.flow.finish(job)
        for job in (a, side):
            self.cmd("select", job["key"], "--reason", "examined all choices")
        (dependent,) = self.flow.dispatch()
        self.flow.finish(dependent)
        self.cmd("select", dependent["key"], "--reason", "complete")
        release = self.cmd("integrate")
        self.assertNotIn(
            "Waiting for user confirmation or for the run to resume", self.cmd("watch")["gate_issues"]
        )
        for req in self.cmd("status")["plan"]["requirements"]:
            self.cmd("accept", req["id"], "--evidence", "matches")
        self.cmd("deliver", "--evidence", "ok")
        self.assertEqual(self.cmd("watch")["gate_issues"], [])
        Path(self.flow.home, release["directory"], release["artifacts"][0]["path"]).write_bytes(b"changed")
        self.assertTrue(self.cmd("watch")["checks"])
        self.assertEqual(self.cmd("status")["phase"], "delivered")
