"""Real SQLite writer conflicts during synthetic Codex session recovery."""

from contextlib import contextmanager
import sqlite3
import unittest
from unittest.mock import patch

import test_review_recovery
from swarm_it import board, hooks, runtime, store


class SessionRecovery(unittest.TestCase):
    def setUp(self):
        # Single-worker legacy recovery fixture, not an executable production policy.
        self.enterContext(patch("swarm_it.participation.MINIMUM", 0))
        self.flow = test_review_recovery.RecoveryTests()
        self.addCleanup(self.flow.doCleanups)
        self.flow.setUp()
        self.cmd = self.flow.cmd
        self.observe = self.flow.observe
        url = "http://127.0.0.1:12345/" + "x" * 32 + "/"
        self.enterContext(patch.object(board, "live_url", return_value=url))
        self.enterContext(patch.object(board, "_marker", return_value=url))
        registration = {"ok": True, "skill": True, "hooks": {k: {"ok": True} for k in hooks.EVENTS}}
        self.enterContext(patch.object(runtime, "registration", return_value=(registration, url)))
        self.cmd("confirm", self.cmd("status")["fingerprint"], "--evidence", "fixture approval")
        self.credentials()
        self.assertTrue(self.cmd("preflight")["ok"])

    def busy_session_start(self, source):
        root = self.flow.fixture.root
        event = dict(
            hook_event_name="SessionStart", source=source, session_id="synthetic-owner", cwd=str(root)
        )
        connect = store.Store.connect
        errors = []
        with self.flow.db.connect() as writer:
            writer.execute("BEGIN IMMEDIATE")

            @contextmanager
            def impatient(ledger, *args, **kwargs):
                with connect(ledger, *args, **kwargs) as db:
                    db.execute("PRAGMA busy_timeout=0")
                    try:
                        yield db
                    except sqlite3.OperationalError as exc:
                        errors.append(exc.sqlite_errorcode)
                        writer.rollback()  # The separate fault transaction can now succeed.
                        raise

            with patch.object(store.Store, "connect", impatient):
                response = hooks.handle(root, event, runtime.callback)
        self.assertEqual(errors, [sqlite3.SQLITE_BUSY])
        self.assertIn("systemMessage", response)

    def credentials(self):
        self.cmd("persistent", "host", "--evidence", "synthetic signal rechecked")
        for event in ("PreToolUse", "PostToolUse"):
            self.observe(event, tool_name="Bash")

    def test_busy_session_start_retires_old_tool_receipts_until_rechecked(self):
        self.busy_session_start("resume")
        self.assertEqual(self.cmd("status")["gates"]["hooks"], "blocked")
        self.assertFalse(self.cmd("watch")["ready"])
        self.assertFalse(self.cmd("receipts"))
        gate = self.cmd("preflight")
        self.assertFalse(gate["ok"])
        for item in ("PreToolUse", "PostToolUse", "持久模式"):
            self.assertIn(item, str(gate["issues"]))
        state = self.cmd("status")
        self.assertEqual(state["phase"], "paused")
        self.assertEqual(sum(e["kind"] == "hook_failure" for e in state["events"]), 1)
        self.credentials()
        self.cmd("resume", "--evidence", "verified recovery")
        self.assertEqual(self.cmd("watch")["ready"], ["T-A-1"])

    def test_busy_compact_readback_requires_a_new_complete_cycle(self):
        self.observe("PreCompact", trigger="manual")
        self.observe("PostCompact", trigger="manual")
        self.busy_session_start("compact")
        self.observe("SessionStart", source="compact")
        self.credentials()
        gate = self.cmd("preflight")
        self.assertFalse(gate["ok"])
        self.assertIn("压缩", str(gate["issues"]))
        self.observe("PreCompact", trigger="manual")
        self.observe("PostCompact", trigger="manual")
        self.observe("SessionStart", source="compact")
        self.credentials()
        self.cmd("resume", "--evidence", "verified new cycle")
        self.assertEqual(self.cmd("watch")["ready"], ["T-A-1"])
