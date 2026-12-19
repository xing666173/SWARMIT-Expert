"""Replay root compaction and recoverable read failures in a disposable project."""

from pathlib import Path
import unittest
from unittest.mock import patch

import test_runtime
from test_review_recovery import verify_host
from swarm_it.common import SwarmError
from swarm_it.store import principal


class HookFlow(unittest.TestCase):
    def setUp(self):
        self.flow = test_runtime.Workflow()
        self.addCleanup(self.flow.doCleanups)
        self.flow.setUp()
        self.flow.ready()
        self.cmd = self.flow.run_cmd
        self.fire = self.flow.fire

    def host(self):
        with patch.object(verify_host, "principal", return_value=principal(self.flow.actor)):
            return verify_host.check(self.flow.project, "alpha")

    def conflict(self, kind, **fields):
        note = self.flow.home / "findings.md"
        note.write_bytes(b"pending operator note")
        self.fire(kind, **fields)
        # A subsequent tool call can also fail before its command repairs the files.
        self.assertIn("systemMessage", self.fire("PreToolUse", tool_name="Bash"))
        recovery = self.cmd("recover", "--preserve")
        self.assertEqual((Path(recovery["backup"]) / note.name).read_bytes(), b"pending operator note")
        self.fire("PostToolUse", tool_name="Bash")

    def retry(self):
        self.fire("PreCompact", trigger="manual")
        self.fire("PostCompact", trigger="manual")
        self.fire("SessionStart", source="compact")
        self.flow.credentials()
        self.cmd("resume", "--evidence", "new cycle and records checked")
        self.assertFalse(self.host()["errors"])

    def assert_interrupted(self):
        self.flow.credentials()
        self.assertIn("compaction", str(self.cmd("preflight")["issues"]))
        self.assertIn("compaction", str(self.host()["errors"]))
        with self.assertRaisesRegex(SwarmError, "[Cc]ompaction"):
            self.cmd("resume", "--evidence", "late completion")

    def test_failed_session_boundary_survives_later_tool_failure_and_repair(self):
        for event, fields in (
            ("Interrupt", {}),
            ("SessionEnd", {"reason": "other"}),
            ("SessionStart", {"source": "resume"}),
        ):
            for after_post in (False, True):
                with self.subTest(event=event, after_post=after_post):
                    self.fire("PreCompact", trigger="auto")
                    if after_post:
                        self.fire("PostCompact", trigger="auto")
                    self.conflict(event, **fields)
                    if not after_post:
                        self.fire("PostCompact", trigger="auto")
                    self.fire("SessionStart", source="compact")
                    self.assert_interrupted()
                    self.retry()

    def test_failed_compact_readback_does_not_reuse_last_success(self):
        self.fire("UserPromptSubmit")
        self.fire("SubagentStart", child="worker")
        self.fire("PermissionRequest", child="worker")
        self.fire("SubagentStop", child="worker")
        self.fire("Stop")
        self.fire("Interrupt")
        self.fire("SessionEnd", reason="other")
        self.fire("SessionStart", source="resume")
        self.retry()
        self.fire("PostToolUse", tool_name="Bash")
        self.assertEqual(self.host()["code"], 0)
        self.conflict("SessionStart", source="compact")
        self.assert_interrupted()
        self.assertEqual(self.host()["code"], 2)
        self.retry()
        self.fire("PostToolUse", tool_name="Bash")
        self.assertEqual(self.host()["code"], 0)

    def test_takeover_preserves_unconfirmed_cycle_and_requires_new_owner_readbacks(self):
        self.fire("PreCompact", trigger="manual")
        note = self.flow.home / "findings.md"
        note.write_bytes(b"operator note before exit")
        self.fire("SessionEnd", reason="other")
        self.flow.actor = "new-owner"
        result = self.cmd("bind", "--takeover", "--preserve", "--evidence", "old session closed")
        self.assertIn("backup", result)
        self.assertEqual((Path(result["backup"]) / note.name).read_bytes(), b"operator note before exit")
        self.assertTrue(any(e["kind"] == "unconfirmed" for e in self.cmd("status")["events"]))
        self.assertFalse(self.cmd("preflight")["ok"])
        self.assertEqual(self.fire("PostCompact", session="root", trigger="manual"), {})
        self.flow.credentials()
        self.cmd("resume", "--evidence", "new controller verified the files")
        self.assertFalse(self.host()["errors"])
        self.assertIn("PostCompact", self.cmd("preflight")["not_observed"])

    def test_earlier_four_column_fault_ledger_can_still_recover(self):
        store = self.flow.store
        with store.connect() as db:
            db.execute(
                "CREATE TABLE hook_faults (run TEXT PRIMARY KEY, event TEXT, at TEXT, count INTEGER)"
            )
            db.execute("INSERT INTO hook_faults VALUES ('alpha','PostToolUse','2026-12-17',1)")
        self.assertFalse(self.cmd("preflight")["ok"])
        self.flow.credentials()
        self.cmd("resume", "--evidence", "verified recovered projection")
        self.assertFalse(self.host()["errors"])
        self.fire("PreCompact", trigger="manual")
        self.conflict("SessionEnd", reason="other")
        self.fire("PostCompact", trigger="manual")
        self.fire("SessionStart", source="compact")
        self.assert_interrupted()
        self.retry()

    def test_recovered_cycle_preserves_worker_checkpoint_and_pending_correction(self):
        (order,) = self.flow.dispatch()
        key = order["key"]
        self.cmd("report", key, "--done", 1, "--current", "saved", "--next", "verify")
        self.cmd("correct", key, "--instruction", "check the input again")
        self.fire("PreCompact", trigger="manual")
        self.fire("PostCompact", trigger="manual")
        self.conflict("Interrupt")
        self.fire("SessionStart", source="compact")
        self.cmd("report", key, "--current", "safe", "--next", "wait", "--hold", as_child=key)
        self.assert_interrupted()
        self.retry()
        row = next(r for r in self.cmd("status")["rows"] if r["key"] == key)
        self.assertEqual((row["done"], row["status"]), (1, "correcting"))
        self.assertFalse(row["corrections"][0]["ack"])

    def test_child_compaction_fault_is_not_a_root_interruption(self):
        self.fire("PreCompact", trigger="manual")
        self.conflict("PostCompact", child="worker", trigger="auto")
        self.fire("PostCompact", trigger="manual")
        self.fire("SessionStart", source="compact")
        self.flow.credentials()
        self.cmd("resume", "--evidence", "root cycle and records checked")
        self.assertEqual(self.cmd("status")["phase"], "active")
        self.assertFalse(self.host()["errors"])

    def test_failed_interrupt_outside_compaction_needs_recheck_only(self):
        self.conflict("Interrupt")
        self.assertFalse(self.cmd("preflight")["ok"])
        self.flow.credentials()
        self.cmd("resume", "--evidence", "records checked")
        self.assertEqual(self.cmd("status")["phase"], "active")
        self.assertFalse(self.host()["errors"])
