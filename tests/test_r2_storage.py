"""Local recovery and concurrency windows. Session IDs and hook events are fixtures."""

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
from threading import Barrier
import unittest
from unittest.mock import patch

import test_review_recovery
import test_store
from swarm_it import common, controller, hooks, model, runtime, store


class StorageWindows(unittest.TestCase):
    def setUp(self):
        self.flow = test_review_recovery.RecoveryTests()
        self.addCleanup(self.flow.doCleanups)
        self.flow.setUp()
        self.fixture = self.flow.fixture
        self.db = self.flow.db
        self.home = self.flow.home
        self.cmd = self.flow.cmd
        self.note = self.flow.note

    def test_repeated_takeover_same_evidence_invalidates_previous_sequence(self):
        self.flow.observe("SubagentStop", agent_id="finished-worker")
        stops = self.cmd("receipts")
        original = self.cmd("verify")["seq"]
        first = self.flow.takeover()
        self.assertEqual(first["seq"], original + 1)
        stale = ("--expect", str(first["seq"]))
        second = self.cmd(*stale, "bind", "--takeover", "--evidence", "old session closed", actor="third")
        self.assertEqual(second["seq"], first["seq"] + 1)
        self.note.write_bytes(b"handover notes")
        with self.assertRaisesRegex(common.SwarmError, "State has changed"):
            self.flow.takeover(*stale)
        self.assertEqual(self.note.read_bytes(), b"handover notes")
        self.assertEqual(self.db.owner(test_store.RUN), store.principal("third"))
        self.assertEqual(self.cmd("receipts"), stops)
        self.assertEqual(sum(e["kind"] == "bind" for e in self.cmd("status")["events"]), 2)

    def test_unbind_of_already_paused_task_invalidates_previous_sequence(self):
        self.cmd("pause", "--reason", "unbind manually")
        self.cmd("--expect", "2", "unbind")
        self.assertIsNone(self.db.owner(test_store.RUN))
        with self.assertRaisesRegex(common.SwarmError, "State has changed"):
            self.flow.takeover("--expect", "2")
        self.assertEqual(self.fixture.consistent()["seq"], 3)

    def test_nonterminal_unbind_retires_owner_mode_evidence(self):
        self.cmd("persistent", "host", "--evidence", "synthetic signal")
        self.cmd("unbind")
        self.assertEqual(self.cmd("status")["gates"]["persistent"], "unknown")

    def test_rejected_command_cannot_overwrite_a_pending_recovery(self):
        self.fixture.crash()
        self.note.write_bytes(b"note after interrupted projection")
        before = self.fixture.projections()
        for actor, args, error in (
            (
                "different-owner",
                ("report", "T-A-1", "--current", "late", "--next", "wait"),
                "Only the bound main session",
            ),
            ("synthetic-owner", ("report", "T-A-1", "--current", "late", "--next", "wait"), "stale"),
            ("synthetic-owner", ("finding", "check", " "), "nonblank"),
        ):
            with self.subTest(actor=actor, command=args[0]):
                with self.assertRaisesRegex(common.SwarmError, error):
                    self.cmd("--expect", "2", *args, actor=actor)
                self.flow.assert_untouched(before)
                with self.assertRaisesRegex(common.SwarmError, "out of sync"):
                    self.cmd("status")
        result = self.cmd("--expect", "2", "finding", "check", "valid")
        self.assertIn("backup", result)
        self.assertEqual((Path(result["backup"]) / self.note.name).read_bytes(), before[self.note.name])
        self.assertEqual(self.fixture.consistent()["seq"], 3)

    def test_takeover_validation_failure_does_not_publish_or_consume_receipts(self):
        self.flow.observe("PreToolUse", tool_name="Bash")
        receipts = self.cmd("receipts")
        self.note.write_bytes(b"original notes")
        before = self.fixture.projections()
        with patch.object(model, "pause", side_effect=OSError("cannot inspect work folder")):
            with self.assertRaisesRegex(OSError, "work folder"):
                self.flow.takeover()
        self.flow.assert_untouched(before)
        self.assertEqual(self.cmd("receipts"), receipts)
        result = self.flow.takeover("--expect", "1")
        self.assertEqual((Path(result["backup"]) / self.note.name).read_bytes(), b"original notes")
        self.assertEqual(self.cmd("receipts"), [])

    def save_during_flush(self, command):
        flush = store.Store._flush

        def save(db, *args, **kwargs):
            self.note.write_bytes(b"saved between validation and projection")
            return flush(db, *args, **kwargs)

        with patch.object(store.Store, "_flush", save):
            return command()

    def test_final_projection_reports_backup_of_concurrent_editor_save(self):
        result = self.save_during_flush(lambda: self.cmd("finding", "check", "current"))
        self.assertIn("backup", result)
        saved = Path(result["backup"]) / self.note.name
        self.assertEqual(saved.read_bytes(), b"saved between validation and projection")
        self.assertEqual(self.fixture.consistent()["seq"], 2)

    def test_multiple_backups_during_takeover_keep_both_originals(self):
        self.note.write_bytes(b"before takeover")
        result = self.save_during_flush(self.flow.takeover)
        self.assertIn("backup", result)
        self.assertIn("backups", result)
        self.assertEqual((Path(result["backup"]) / self.note.name).read_bytes(), b"before takeover")
        self.assertEqual(
            [(Path(d) / self.note.name).read_bytes() for d in result["backups"]],
            [b"before takeover", b"saved between validation and projection"],
        )
        self.assertEqual(self.fixture.consistent()["seq"], 2)

    def test_invalid_later_target_keeps_earlier_user_edits_in_place(self):
        self.note.write_bytes(b"pending changes")
        alias = self.fixture.root / "alias"
        alias.hardlink_to(self.home / "subExcel.md")
        before = self.fixture.projections()
        with self.assertRaisesRegex(common.SwarmError, "hard link"):
            self.cmd("recover", "--preserve")
        self.flow.assert_untouched(before)
        alias.unlink()
        result = self.cmd("recover", "--preserve")
        self.assertEqual((Path(result["backup"]) / self.note.name).read_bytes(), b"pending changes")
        self.assertEqual(self.fixture.consistent()["seq"], 1)

    def test_recovery_hook_receipt_hashes_actual_committed_entry_generation(self):
        self.fixture.crash()
        self.flow.observe("PreToolUse", tool_name="Bash")
        current = self.cmd("verify")
        (receipt,) = self.cmd("receipts")
        self.assertEqual(receipt["seq"], current["seq"])
        self.assertEqual(receipt["record_hash"], common.digest(common.dumps(current["verified"])))
        self.assertEqual(self.fixture.consistent()["seq"], 2)

    def interrupted_edit_before_hook(self, *repair):
        self.fixture.crash()
        self.note.write_bytes(b"pending note before shell command")
        before = self.fixture.projections()
        event = dict(
            hook_event_name="PreToolUse",
            session_id="synthetic-owner",
            cwd=str(self.fixture.root),
            tool_name="Bash",
        )
        output = hooks.handle(self.fixture.root, event, runtime.callback)
        self.assertNotIn("permissionDecision", output.get("hookSpecificOutput", {}))
        self.assertIn("systemMessage", output)
        self.flow.assert_untouched(before)
        self.assertFalse(self.cmd("receipts"))
        result = self.cmd("--expect", "2", *repair)
        self.assertEqual((Path(result["backup"]) / self.note.name).read_bytes(), before[self.note.name])
        self.assertEqual(self.cmd("status")["gates"]["hooks"], "blocked")
        self.flow.observe("PostToolUse", tool_name="Bash")
        current = self.fixture.consistent()
        self.assertEqual(current["phase"], "paused")
        self.assertEqual(sum(e["kind"] == "hook_failure" for e in current["events"]), 1)
        self.assertEqual([r["event"] for r in self.cmd("receipts")], ["PostToolUse"])

    def test_shell_hook_leaves_conflicting_projection_for_verify(self):
        self.interrupted_edit_before_hook("verify")

    def test_shell_hook_leaves_conflicting_projection_for_explicit_recovery(self):
        self.interrupted_edit_before_hook("recover", "--preserve")

    def test_other_session_cannot_replay_conflicting_note_on_read(self):
        self.fixture.crash()
        self.note.write_bytes(b"check with the owner first")
        before = self.fixture.projections()
        for cmd in ("watch", "verify"):
            with self.subTest(cmd=cmd):
                with self.assertRaises(common.SwarmError):
                    self.cmd(cmd, actor="different-owner")
                self.flow.assert_untouched(before)
        restored = self.cmd("verify")
        self.assertIn("backup", restored)
        self.assertEqual((Path(restored["backup"]) / self.note.name).read_bytes(), before[self.note.name])
        self.assertEqual(self.cmd("verify", actor="different-owner")["seq"], restored["seq"])

    def test_concurrent_same_sequence_controls_commit_once(self):
        barrier = Barrier(2)

        def attempt(label):
            args = self.flow.parser.parse_args(
                [
                    "--root",
                    str(self.fixture.root),
                    "--run",
                    test_store.RUN,
                    "--expect",
                    "1",
                    "finding",
                    "check",
                    label,
                ]
            )
            barrier.wait(timeout=5)
            try:
                controller.execute(args)
                return label
            except common.SwarmError as exc:
                self.assertIn("State has changed", str(exc))
                return None

        identity = {"CODEX_THREAD_ID": "synthetic-owner", "CODEX_SESSION_ID": "synthetic-owner"}
        with patch.dict(os.environ, identity), ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(attempt, ["first", "second"]))
        winners = [label for label in results if label is not None]
        self.assertEqual(len(winners), 1)
        current = self.fixture.consistent()
        self.assertEqual(current["seq"], 2)
        self.assertEqual([e["message"] for e in current["findings"]], winners)
        self.assertEqual(
            [e["message"] for e in current["events"] if e["kind"] == "finding"], ["check · " + winners[0]]
        )


if __name__ == "__main__":
    unittest.main()
