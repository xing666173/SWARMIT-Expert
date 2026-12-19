"""Real SQLite conflicts lasting past both transactions, with synthetic host events."""

from contextlib import contextmanager
import unittest
from unittest.mock import patch

import test_runtime
from swarm_it import store
from swarm_it.common import SwarmError


class DeferredFailure(unittest.TestCase):
    def setUp(self):
        self.flow = test_runtime.Workflow()
        self.addCleanup(self.flow.doCleanups)
        self.flow.setUp()
        self.flow.ready()
        self.cmd = self.flow.run_cmd
        self.fire = self.flow.fire
        self.ledger = self.flow.store

    def contend(self, mode, kind, **fields):
        connect = store.Store.connect

        @contextmanager
        def impatient(ledger, *args, **kwargs):
            with connect(ledger, *args, **kwargs) as db:
                db.execute("PRAGMA busy_timeout=0")
                yield db

        with self.ledger.connect() as writer:
            writer.execute(mode)
            with patch.object(store.Store, "connect", impatient):
                response = self.fire(kind, **fields)
        if kind != "SessionEnd":
            self.assertIn("systemMessage", response)
        return response

    def test_write_lock_outlives_failure_log_and_readers_do_not_clear_it(self):
        before = self.cmd("status")
        self.contend("BEGIN IMMEDIATE", "SessionStart", source="resume")
        self.assertEqual(self.cmd("status")["gates"]["hooks"], "blocked")
        self.assertFalse(self.cmd("watch")["ready"])
        self.assertEqual(self.cmd("verify")["seq"], before["seq"])
        self.assertEqual(self.cmd("status")["gates"]["hooks"], "blocked")
        with self.assertRaises(SwarmError):
            self.cmd("reserve", "--slots", 1)
        after = self.cmd("status")
        self.assertEqual(after["phase"], "paused")
        self.assertFalse(self.cmd("receipts"))
        self.assertEqual(sum(e["kind"] == "hook_failure" for e in after["events"]), 1)
        self.flow.credentials()
        self.cmd("resume", "--evidence", "rechecked")
        self.assertTrue(self.cmd("watch")["ready"])

    def test_exclusive_lock_during_lookup_cannot_reuse_previous_evidence(self):
        self.contend("BEGIN EXCLUSIVE", "Interrupt")
        self.assertFalse(self.cmd("watch")["ready"])
        self.assertFalse(self.cmd("preflight")["ok"])
        self.assertEqual(self.cmd("status")["phase"], "paused")

    def test_missing_session_end_stdout_does_not_mean_success(self):
        self.assertEqual(self.contend("BEGIN IMMEDIATE", "SessionEnd"), {})
        self.assertFalse(self.cmd("preflight")["ok"])

    def test_unrelated_session_failure_does_not_suspend_a_different_owner(self):
        self.contend("BEGIN EXCLUSIVE", "SessionStart", source="resume", session="not-the-owner")
        self.assertTrue(self.cmd("preflight")["ok"])
        self.assertTrue(self.cmd("watch")["ready"])

    def test_rollback_and_later_tool_do_not_hide_failed_compact_readback(self):
        self.fire("PreCompact", trigger="manual")
        self.fire("PostCompact", trigger="manual")
        self.contend("BEGIN IMMEDIATE", "SessionStart", source="compact")
        self.contend("BEGIN IMMEDIATE", "PostToolUse", tool_name="Bash")
        with self.assertRaises(SwarmError):
            self.cmd("stop", "P01-A-1", "--reason", "no work dispatched")
        self.assertEqual(self.cmd("status")["gates"]["hooks"], "blocked")
        self.fire("SessionStart", source="compact")
        self.flow.credentials()
        self.assertFalse(self.cmd("preflight")["ok"])
        self.fire("PreCompact", trigger="auto")
        self.fire("PostCompact", trigger="auto")
        self.fire("SessionStart", source="compact")
        self.flow.credentials()
        self.cmd("resume", "--evidence", "verified full compact cycle")
        self.assertTrue(self.cmd("watch")["ready"])

    def test_denied_dispatch_leaves_no_permit_and_requires_review(self):
        self.cmd("reserve", "--slots", 1)
        response = self.contend("BEGIN IMMEDIATE", "PreToolUse", tool_name="collaboration.spawn_agent")
        self.assertEqual(response["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertFalse(any(r.get("permitted") for r in self.cmd("status")["rows"]))
        self.assertFalse(self.cmd("preflight")["ok"])
