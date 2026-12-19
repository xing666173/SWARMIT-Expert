"""Second review of host boundaries. All events and registration are local fixtures."""

import json
import unittest
from unittest.mock import patch

import bootstrap  # noqa: F401
import test_runtime
from test_review_recovery import verify_host
from test_review_runtime import Clock
from swarm_it import common, runtime
from swarm_it.store import principal


class HookBoundaries(unittest.TestCase):
    def setUp(self):
        Clock.seconds = 0
        self.enterContext(patch.object(common, "datetime", Clock))
        self.flow = test_runtime.Workflow()
        self.addCleanup(self.flow.doCleanups)
        self.flow.setUp()
        self.flow.ready()
        self.cmd = self.flow.run_cmd
        self.fire = self.flow.fire

    def host(self):
        with patch.object(verify_host, "principal", return_value=principal(self.flow.actor)):
            return verify_host.check(self.flow.project, "alpha")["ledger"]

    def compact(self, before, after, *, interrupt=None):
        self.fire("PreCompact", **before)
        if interrupt == "before":
            self.fire("Interrupt")
        self.fire("PostCompact", **after)
        if interrupt == "after":
            self.fire("SessionEnd", reason="other")
        self.fire("SessionStart", source="compact")
        self.flow.credentials()

    def assert_incomplete(self):
        gate = self.cmd("preflight")
        self.assertFalse(gate["ok"])
        self.assertIn("compaction", str(gate["issues"]))
        self.assertIn("compaction", str(self.host()["errors"]))
        with self.assertRaisesRegex(common.SwarmError, "compaction"):
            self.cmd("resume", "--evidence", "late callback")
        self.assertEqual(self.cmd("status")["phase"], "paused")

    def test_compaction_requires_compatible_trigger_and_recovers(self):
        auto = {"trigger": "auto"}
        manual = {"trigger": "manual"}
        for before, after in ((auto, manual), (manual, {}), ({}, auto)):
            with self.subTest(before=before, after=after):
                self.compact(before, after)
                self.assert_incomplete()
                self.compact(manual, manual)
                self.cmd("resume", "--evidence", "complete new checkpoint")
                self.assertEqual(self.cmd("status")["phase"], "active")
                self.assertNotIn("Missing matching triggers", str(self.host()["pending"]))

    def test_legacy_compaction_without_trigger_records_weaker_evidence(self):
        self.compact({}, {})
        self.assertTrue(self.cmd("preflight")["ok"])
        self.cmd("resume", "--evidence", "checked full sequence")
        self.assertIn("trigger", (self.flow.home / "progress.md").read_text("utf-8"))
        self.assertIn("Missing matching triggers", str(self.host()["pending"]))
        self.compact({"trigger": "auto"}, {"trigger": "auto"})
        self.assertNotIn("Missing matching triggers", str(self.host()["pending"]))

    def test_unrecognized_compaction_trigger_neither_matches_nor_leaks(self):
        unsupported = {"trigger": "fixture-extension"}
        self.compact(unsupported, unsupported)
        self.assert_incomplete()
        self.assertNotIn("fixture-extension", str(self.cmd("status")))

    def test_interruption_breaks_compaction_even_if_late_events_arrive(self):
        manual = {"trigger": "manual"}
        for when in ("before", "after"):
            with self.subTest(interrupt=when):
                self.compact(manual, manual, interrupt=when)
                self.assert_incomplete()
                self.compact(manual, manual)
                self.cmd("resume", "--evidence", "new uninterrupted checkpoint")

    def test_restart_needs_fresh_root_receipts_and_persistent_evidence(self):
        self.fire("SessionStart", source="startup")
        gate = self.cmd("preflight")
        self.assertFalse(gate["ok"])
        for missing in ("PreToolUse", "PostToolUse", "persistent mode"):
            self.assertIn(missing, str(gate["issues"]))
        self.flow.credentials()
        self.cmd("resume", "--evidence", "restart verified")
        self.assertTrue(self.cmd("watch")["ready"])

    def test_preflight_does_not_credit_child_lifecycle_to_controller(self):
        for event in ("Interrupt", "SessionEnd", "SessionStart", "Stop", "PermissionRequest"):
            self.fire(event, child="worker")
        result = self.cmd("preflight")
        self.assertTrue(result["ok"])
        self.assertNotIn("PermissionRequest", result["not_observed"])
        ledger = self.host()
        for event in ("Interrupt", "SessionEnd", "SessionStart", "Stop"):
            self.assertIsNone(ledger["events"][event]["seq"])
            self.assertIn(event, result["not_observed"])
        self.fire("Stop")
        self.assertNotIn("Stop", self.cmd("preflight")["not_observed"])

    def test_readonly_check_uses_sequence_when_stop_and_start_share_time(self):
        self.fire("SubagentStop", child="worker")
        self.fire("SubagentStart", child="worker")
        observations = self.host()
        start = observations["events"]["SubagentStart"]
        stop = observations["events"]["SubagentStop"]
        self.assertEqual(start["at"], stop["at"])
        self.assertGreater(start["seq"], stop["seq"])
        self.assertIn("missing matching stop receipts", str(observations["pending"]))
        self.fire("SubagentStop", child="worker")
        self.assertNotIn("missing matching stop receipts", str(self.host()["pending"]))

    def test_expired_persistence_pauses_on_first_worker_callback(self):
        (order,) = self.flow.dispatch()
        Clock.seconds += runtime.FRESH_SECONDS + 1
        response = self.fire("PreToolUse", child=order["key"], tool_name="Bash")
        self.assertIn('"phase":"paused"', response["hookSpecificOutput"]["additionalContext"])
        self.assertEqual(self.cmd("status")["phase"], "paused")
        self.cmd("report", order["key"], "--current", "safe", "--next", "wait", "--hold")
        self.flow.credentials()
        self.cmd("resume", "--evidence", "worker and host rechecked")
        self.assertEqual(self.cmd("status")["phase"], "active")

    def test_watch_requires_preflight_on_current_confirmed_plan(self):
        plan = json.loads(self.flow.plan.read_bytes())
        plan.update(version="V2", goal="revised scope")
        target = self.flow.project / "replacement.json"
        target.write_text(json.dumps(plan), "utf-8")
        updated = self.cmd("revise", target, "--reason", "different scope")
        self.cmd("confirm", updated["fingerprint"], "--evidence", "updated approval")
        self.assertFalse(self.cmd("watch")["ready"])
        self.assertNotEqual(self.cmd("status")["gates"]["hooks"], "verified")
        self.assertTrue(self.cmd("preflight")["ok"])
        self.assertTrue(self.cmd("watch")["ready"])

    def test_stopped_round_is_not_a_pending_instruction_after_restore(self):
        (order,) = self.flow.dispatch()
        key = order["key"]
        self.cmd("correct", key, "--instruction", "first approach superseded")
        self.cmd("stop", key, "--reason", "worker interrupted")
        response = self.fire("SessionStart", source="resume")
        text = response["hookSpecificOutput"]["additionalContext"]
        body = json.loads(text[text.index("{") :])
        self.assertNotIn(key, body["pending_ack"])
        self.assertIn("first approach superseded", (self.flow.home / "subExcel.md").read_text("utf-8"))

    def test_compact_context_flags_all_count_limits_for_short_keys(self):
        state = self.flow.store.read("alpha")
        state["rows"] = [dict(state["rows"][0], key=f"K{i}") for i in range(13)]
        hashes = {"subExcel.md": "a" * 64}

        def view():
            text = runtime.context(state, "owner", "owner", hashes, True)
            self.assertLess(len(text), 4096)
            return json.loads(text[text.index("{") :])

        self.assertEqual(len(view()["open"]), 12)
        self.assertTrue(view().get("truncated"))
        state["rows"] = []
        state["selected"] = {str(i): f"K{i}" for i in range(11)}
        self.assertEqual(len(view()["selected"]), 10)
        self.assertTrue(view().get("truncated"))
        state["selected"].clear()
        self.assertFalse(view().get("truncated"))


if __name__ == "__main__":
    unittest.main()
