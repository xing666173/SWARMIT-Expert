"""Synthetic sessions interleaved at the lock boundaries of one temporary ledger."""

import os
from pathlib import Path
import unittest
from unittest.mock import patch

import test_review_recovery
import test_store
from swarm_it import board, controller, hooks, model, quality, records, runtime, store
from swarm_it.common import SwarmError


class HandoffWindows(unittest.TestCase):
    def setUp(self):
        self.flow = test_review_recovery.RecoveryTests()
        self.addCleanup(self.flow.doCleanups)
        self.flow.setUp()
        self.cmd = self.flow.cmd
        self.db = self.flow.db
        self.note = self.flow.note
        self.url = "http://127.0.0.1:12345/" + "x" * 32 + "/"
        self.enterContext(patch.object(board, "live_url", return_value=self.url))
        self.enterContext(patch.object(board, "_marker", return_value=self.url))

    def interrupted(self, *args, actor="synthetic-owner"):
        with (
            patch.object(store.Store, "_flush", side_effect=OSError("interrupted after commit")),
            self.assertRaisesRegex(OSError, "interrupted after commit"),
        ):
            self.cmd(*args, actor=actor)

    def handoff(self):
        self.interrupted("bind", "--takeover", "--evidence", "old owner offline", actor="different-owner")
        self.assertEqual(self.db.owner(test_store.RUN), test_store.OTHER)

    def check_backup(self, seq, actor="synthetic-owner"):
        before = self.note.read_bytes()
        result = self.cmd("--expect", str(seq), "verify", actor=actor)
        self.assertEqual((Path(result["backup"]) / self.note.name).read_bytes(), before)
        self.assertEqual(self.flow.fixture.consistent()["seq"], seq)

    def test_superseded_writer_cannot_recover_the_new_owners_commit(self):
        flush = store.Store._flush

        def after_commit(ledger, *args, **kwargs):
            self.handoff()
            self.note.write_bytes(b"note belonging to the incoming controller")
            return flush(ledger, *args, **kwargs)

        with patch.object(store.Store, "_flush", after_commit):
            result = self.cmd("--expect", "1", "finding", "check", "outgoing controller")
        self.assertEqual(self.note.read_bytes(), b"note belonging to the incoming controller")
        self.assertFalse((self.flow.home / "backups").exists())
        self.assertNotIn("backup", result)
        self.assertTrue(result.get("state_changed"))
        self.check_backup(3, "different-owner")

    def test_old_hook_cannot_finish_a_later_owners_interrupted_projection(self):
        checked = store.Store.checked

        def after_commit(ledger, *args, **kwargs):
            self.handoff()
            return checked(ledger, *args, **kwargs)

        root = self.flow.fixture.root
        event = dict(hook_event_name="SessionStart", session_id="synthetic-owner", cwd=str(root))
        with patch.object(store.Store, "checked", after_commit):
            response = hooks.handle(root, event, runtime.callback)
        self.assertNotIn('"rev":', str(response))
        with self.assertRaisesRegex(SwarmError, "out of sync"):
            self.cmd("status", actor="different-owner")
        self.assertEqual(self.cmd("verify", actor="different-owner")["seq"], 3)
        self.assertFalse(self.cmd("receipts", actor="different-owner"))
        self.assertNotIn("Readback failures", str(self.cmd("status", actor="different-owner")))

    def prepare(self, worker=False):
        with self.db.edit(test_store.RUN, owner=test_store.OWNER) as (s, *_):
            if not worker:
                # A single ready assignment, then seven independent follow-ups.
                template = s["plan"]["tasks"][0]
                first = dict(template, id="Base")
                variants = [dict(template["variants"][0], id=k) for k in "ABCDEFG"]
                checks = dict(template, id="Compare", depends=["Base"], variants=variants)
                plan = dict(s["plan"], version="V2", tasks=[first, checks])
                model.revise(s, model.validate(plan), "eight-worker inspection fixture")
            model.confirm(s, records.plan_hash(s["plan"]), "fixture approval")
            runtime.persistent(s, "host", "synthetic signal")
            if worker:
                model.reserve(s, 1)
                model.start(s, "T-A-1", "test worker", store.principal("synthetic-worker"))
        if not worker:
            for event in ("PreToolUse", "PostToolUse"):
                self.flow.observe(event, tool_name="Bash")
            registration = {"ok": True, "skill": True, "hooks": {k: {"ok": True} for k in hooks.EVENTS}}
            with patch.object(runtime, "registration", return_value=(registration, self.url)):
                self.assertTrue(self.cmd("preflight")["ok"])
            self.assertEqual(self.cmd("watch")["ready"], ["Base-A-1"])

    def during_watch(self, action, *args):
        inspect = quality.blocked_inputs
        actions = [action]

        def during_scan(s, home):
            if actions:
                actions.pop()()
            return inspect(s, home)

        with patch.object(quality, "blocked_inputs", during_scan):
            return self.cmd(*args, "watch")

    def test_watch_detects_a_projection_changed_during_inspection(self):
        self.prepare()
        with self.assertRaisesRegex(SwarmError, "findings.md"):
            self.during_watch(lambda: self.note.write_bytes(b"saved while checking work"))
        self.assertEqual(self.note.read_bytes(), b"saved while checking work")
        self.assertFalse((self.flow.home / "backups").exists())
        self.cmd("recover", "--preserve")
        self.assertEqual(self.cmd("watch")["ready"], ["Base-A-1"])

    def test_watch_does_not_drop_a_new_fault_at_the_same_sequence(self):
        self.prepare()
        seq = self.cmd("verify")["seq"]
        result = self.during_watch(
            lambda: self.db.log_fault(test_store.RUN, test_store.OWNER, "PreToolUse")
        )
        self.assertEqual(result["seq"], seq)
        self.assertFalse(result["ready"])
        self.assertIn("Readback failures", str(result["gate_issues"]))
        self.assertEqual(self.cmd("watch"), result)

    def child(self, *args):
        command = self.flow.parser.parse_args(
            ["--root", str(self.flow.fixture.root), "--run", test_store.RUN, *args]
        )
        identity = {"CODEX_THREAD_ID": "synthetic-worker", "CODEX_SESSION_ID": "synthetic-owner"}
        with patch.dict(os.environ, identity):
            return controller.execute(command)

    def report(self, seq):
        return self.child("--expect", str(seq), "report", "T-A-1", "--current", "saved", "--next", "check")

    def test_worker_cannot_clear_a_conflicting_projection_on_an_unbound_run(self):
        self.interrupted("unbind")
        self.note.write_bytes(b"after unbind")
        for command in ("verify", "watch"):
            with self.subTest(command=command), self.assertRaises(SwarmError):
                self.child(command)
        self.assertEqual(self.note.read_bytes(), b"after unbind")
        self.check_backup(2, actor="")

    def test_anonymous_terminal_cannot_clear_a_bound_owners_conflicting_note(self):
        self.interrupted("finding", "check", "saved")
        self.note.write_bytes(b"owner has not reviewed this")
        for command in (("recover", "--preserve"), ("verify",), ("watch",)):
            with self.subTest(command=command), self.assertRaises(SwarmError):
                self.cmd(*command, actor="")
        self.assertEqual(self.note.read_bytes(), b"owner has not reviewed this")
        self.check_backup(2)
        self.assertEqual(self.cmd("verify", actor="")["seq"], 2)

    def test_valid_worker_report_waits_for_controller_recovery_of_conflict(self):
        self.prepare(worker=True)
        self.interrupted("finding", "check", "saved")
        self.note.write_bytes(b"unread handover")
        with self.assertRaisesRegex(SwarmError, "verify"):
            self.report(3)
        self.assertEqual(self.note.read_bytes(), b"unread handover")
        self.assertIsNone(self.db.read(test_store.RUN)["rows"][0]["reported_at"])
        self.check_backup(3)
        self.assertEqual(self.report(3)["seq"], 4)
        self.assertEqual(self.cmd("status")["rows"][0]["current"], "saved")

    def test_worker_report_committed_before_a_conflict_is_never_replayed(self):
        self.prepare(worker=True)
        flush = store.Store._flush

        def after_commit(ledger, *args, **kwargs):
            self.note.write_bytes(b"written after the report")
            return flush(ledger, *args, **kwargs)

        with (
            patch.object(store.Store, "_flush", after_commit),
            self.assertRaisesRegex(SwarmError, "verify"),
        ):
            self.report(2)
        self.assertEqual(self.note.read_bytes(), b"written after the report")
        with self.assertRaisesRegex(SwarmError, "State has changed"):
            self.report(2)
        self.check_backup(3)
        self.assertEqual(sum(e["kind"] == "report" for e in self.cmd("status")["events"]), 1)
