"""Interleave real controller transactions during watch. Codex events are fixtures."""

from pathlib import Path
import unittest
from unittest.mock import patch

import test_runtime
from swarm_it import quality, store
from swarm_it.common import SwarmError


class WatchRefresh(unittest.TestCase):
    def setUp(self):
        self.flow = test_runtime.Workflow()
        self.addCleanup(self.flow.doCleanups)
        self.flow.setUp()
        self.flow.ready()
        self.cmd = self.flow.run_cmd
        (first,) = self.flow.dispatch()
        self.worker = first["key"]
        self.cmd("read", self.worker, as_child=self.worker)
        self.before = self.cmd("watch")
        self.assertEqual(len(self.before["ready"]), 2)
        self.reads = []

    def report(self):
        self.cmd("report", self.worker, "--current", "working", "--next", "review", as_child=self.worker)

    def interleave(self, actions, *command):
        inspect = quality.blocked_inputs

        def inspect_while_other_command_commits(state, home):
            self.reads.append(state["seq"])
            self.assertLessEqual(len(self.reads), 2)
            if actions:
                with patch.object(quality, "blocked_inputs", inspect):
                    actions.pop(0)()
            return inspect(state, home)

        with patch.object(quality, "blocked_inputs", inspect_while_other_command_commits):
            return self.cmd(*command)

    def assert_refresh_needed(self, result):
        self.assertTrue(result.get("state_changed"))
        self.assertEqual(result["ready"], [])
        self.assertEqual(result["dependency_ready"], [])
        self.assertEqual(result["queued"], [])
        self.assertIn("watch", str(result["gate_issues"]))
        self.assertNotIn("preflight", str(result["gate_issues"]))

    def test_report_during_watch_does_not_lose_available_work(self):
        result = self.interleave([self.report], "watch")
        self.assertEqual(result["ready"], self.before["ready"])
        self.assertEqual(result["gate_issues"], [])
        self.assertEqual(result["seq"], self.before["seq"] + 1)
        self.assertEqual(result["seq"], self.cmd("verify")["seq"])
        self.assertEqual(self.cmd("status")["gates"]["hooks"], "verified")

    def test_a_concurrent_note_does_not_turn_valid_hooks_into_a_preflight_error(self):
        result = self.interleave([lambda: self.cmd("finding", "check", "review note")], "watch")
        status = self.cmd("status")
        self.assertEqual(status["gates"]["hooks"], "verified")
        self.assertEqual(len(status["findings"]), 1)
        # Check only the diagnosis here. Separate tests enforce a current sequence.
        self.assertEqual(result["gate_issues"], [])
        self.assertEqual(result["ready"], self.before["ready"])

    def test_watch_recomputes_available_work_after_a_concurrent_reservation(self):
        result = self.interleave([lambda: self.cmd("reserve", "--slots", 1)], "watch")
        self.assertEqual(result["ready"], self.before["ready"][1:])
        self.assertEqual(result, self.cmd("watch"))

    def test_watch_rechecks_committed_report_whose_projection_was_interrupted(self):
        def interrupted_report():
            with patch.object(store.Store, "_flush", side_effect=OSError("interrupted after commit")):
                with self.assertRaisesRegex(OSError, "interrupted after commit"):
                    self.report()

        result = self.interleave([interrupted_report], "watch")
        seq = self.before["seq"]
        self.assertEqual(self.reads, [seq, seq + 1])
        self.assertEqual(result["seq"], seq + 1)
        self.assertEqual(result["gate_issues"], [])
        self.assertEqual(result["ready"], self.before["ready"])
        self.assertEqual(self.cmd("status")["gates"]["hooks"], "verified")
        self.assertEqual(self.cmd("verify")["seq"], seq + 1)

    def test_continuous_reports_request_refresh_without_unbounded_retry(self):
        result = self.interleave([self.report, self.report], "watch")
        self.assertEqual(len(self.reads), 2)
        self.assert_refresh_needed(result)
        self.assertEqual(self.cmd("watch")["ready"], self.before["ready"])

    def test_watch_does_not_advance_past_explicit_expectation(self):
        seq = self.before["seq"]
        result = self.interleave([self.report], "--expect", seq, "watch")
        self.assertEqual(self.reads, [seq])
        self.assertEqual(result["seq"], seq)
        self.assert_refresh_needed(result)
        with self.assertRaisesRegex(SwarmError, "状态已变化"):
            self.cmd("--expect", seq, "watch")

    def test_advice_after_write_does_not_replay_a_completed_command(self):
        result = self.interleave([self.report], "finding", "check", "interleaved")
        self.assertEqual(self.reads, [self.before["seq"] + 1])
        self.assert_refresh_needed(result)
        self.assertEqual(len(self.cmd("status")["findings"]), 1)

    def test_watch_keeps_interrupted_projection_backup_on_concurrent_report(self):
        with patch.object(store.Store, "_flush", side_effect=OSError("interrupted")):
            with self.assertRaisesRegex(OSError, "interrupted"):
                self.cmd("finding", "check", "interrupted projection")
        note = self.flow.home / "findings.md"
        note.write_bytes(b"handover note")
        result = self.interleave([self.report], "watch")
        self.assertIn("backup", result)
        self.assertEqual((Path(result["backup"]) / note.name).read_bytes(), b"handover note")
        self.assertEqual(len(self.reads), 1)
        self.assert_refresh_needed(result)
        self.assertNotIn("backup", self.cmd("watch"))
