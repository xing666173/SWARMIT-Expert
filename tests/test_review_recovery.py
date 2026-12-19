"""Recovery checks with real temporary files and synthetic controller identities."""

from contextlib import redirect_stdout
import importlib.util
from io import StringIO
import os
from pathlib import Path
import unittest
from unittest.mock import patch

import bootstrap
import swarm
import test_store
from swarm_it import controller, runtime
from swarm_it.common import SwarmError

spec = importlib.util.spec_from_file_location("review_host", bootstrap.ROOT / "tools/verify_host.py")
verify_host = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verify_host)


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.fixture = test_store.StoreTests()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.home = self.fixture.home
        self.db = self.fixture.db
        self.note = self.home / "findings.md"
        self.parser = swarm.parser()

    def cmd(self, *args, actor="synthetic-owner"):
        command = self.parser.parse_args(["--root", str(self.fixture.root), "--run", test_store.RUN, *args])
        with patch.dict(os.environ, {"CODEX_THREAD_ID": actor, "CODEX_SESSION_ID": actor}):
            return controller.execute(command)

    def takeover(self, *flags):
        return self.cmd(
            *flags,
            "bind",
            "--takeover",
            "--preserve",
            "--evidence",
            "old session closed",
            actor="different-owner",
        )

    def assert_untouched(self, before):
        self.assertEqual(before, self.fixture.projections())
        self.assertFalse((self.home / "backups").exists())
        self.assertEqual(self.db.owner(test_store.RUN), test_store.OWNER)

    def test_stale_recover_preserves_working_copy_until_current_sequence(self):
        self.cmd("finding", "check", "new observation")
        self.note.write_bytes(b"pending local note")
        before = self.fixture.projections()
        with self.assertRaisesRegex(SwarmError, "State has changed"):
            self.cmd("--expect", "1", "recover", "--preserve")
        self.assert_untouched(before)
        restored = self.cmd("--expect", "2", "recover", "--preserve")
        self.assertEqual((Path(restored["backup"]) / self.note.name).read_bytes(), b"pending local note")
        self.assertEqual(self.fixture.consistent()["seq"], 2)

    def test_stale_takeover_cannot_publish_even_with_preserve(self):
        self.cmd("finding", "check", "new observation")
        self.note.write_bytes(b"handover notes")
        before = self.fixture.projections()
        with self.assertRaisesRegex(SwarmError, "State has changed"):
            self.takeover("--expect", "1")
        self.assert_untouched(before)
        self.assertEqual(self.takeover("--expect", "2")["phase"], "paused")
        self.assertEqual(self.db.owner(test_store.RUN), test_store.OTHER)
        self.assertEqual(next(self.home.glob("backups/*/findings.md")).read_bytes(), b"handover notes")

    def test_terminal_takeover_cannot_publish(self):
        self.cmd("cancel", "--reason", "finished fixture")
        self.note.write_bytes(b"closing notes")
        before = self.fixture.projections()
        with self.assertRaisesRegex(SwarmError, "completed run"):
            self.takeover()
        self.assert_untouched(before)

    def test_stale_edit_cannot_replay_interrupted_projection(self):
        self.fixture.crash()
        before = self.fixture.projections()
        with self.assertRaisesRegex(SwarmError, "State has changed"):
            self.cmd("--expect", "1", "finding", "check", "stale")
        self.assert_untouched(before)
        self.cmd("--expect", "2", "finding", "check", "current")
        self.assertEqual(self.fixture.consistent()["seq"], 3)

    def test_refused_binding_leaves_dirty_files_for_eligible_owner(self):
        self.fixture.crash()
        before = self.fixture.projections()
        with self.assertRaisesRegex(SwarmError, "previous binding"):
            self.cmd("bind", "--evidence", "missing takeover", actor="different-owner")
        self.assert_untouched(before)
        self.assertEqual(self.takeover()["phase"], "paused")
        self.assertEqual(self.fixture.consistent()["seq"], 3)

    def test_stale_check_cannot_publish_a_dirty_projection(self):
        self.fixture.crash()
        self.note.write_bytes(b"local work after interruption")
        before = self.fixture.projections()
        for command in ("watch", "verify"):
            with self.subTest(command=command):
                with self.assertRaisesRegex(SwarmError, "State has changed"):
                    self.cmd("--expect", "1", command)
                self.assert_untouched(before)
        result = self.cmd("--expect", "2", "verify")
        self.assertIn("backup", result)
        restored = Path(result["backup"]) / self.note.name
        self.assertEqual(restored.read_bytes(), b"local work after interruption")

    def test_verify_reports_conflict_backup_on_interrupted_projection_only(self):
        self.fixture.crash()
        self.note.write_bytes(b"note saved after interruption")
        result = self.cmd("verify")
        self.assertEqual(result["seq"], 2)
        self.assertEqual(len(result["verified"]), 4)
        self.assertIn("backup", result)
        backup = Path(result["backup"]) / self.note.name
        self.assertEqual(backup.read_bytes(), b"note saved after interruption")
        self.assertNotIn("backup", self.cmd("verify"))
        self.assertEqual(self.fixture.consistent()["seq"], 2)

    def test_watch_reports_backup_if_it_replays_the_projection_first(self):
        self.fixture.crash()
        self.note.write_bytes(b"local note")
        result = self.cmd("watch")
        self.assertIn("backup", result)
        self.assertEqual((Path(result["backup"]) / self.note.name).read_bytes(), b"local note")
        self.assertNotIn("backup", self.cmd("watch"))

    def test_unbind_preserves_terminal_receipts_but_releases_owner(self):
        for event in ("PreToolUse", "PostToolUse"):
            runtime.callback(
                self.fixture.root,
                dict(hook_event_name=event, session_id="synthetic-owner", tool_name="Bash"),
            )
        self.cmd("cancel", "--reason", "fixture complete")
        before = self.cmd("receipts")
        self.assertEqual(len(before), 2)
        self.cmd("unbind")
        self.assertIsNone(self.db.lookup(test_store.OWNER))
        self.assertEqual(self.cmd("receipts"), before)
        state = test_store.state()
        state["id"] = "new-run"
        self.db.create(state, test_store.OWNER)
        self.assertEqual(self.db.receipts("new-run"), [])
        self.assertEqual(self.cmd("receipts"), before)

    def test_nonterminal_unbind_still_clears_previous_session_checks(self):
        runtime.callback(
            self.fixture.root,
            dict(hook_event_name="PreToolUse", session_id="synthetic-owner", tool_name="Bash"),
        )
        self.assertTrue(self.cmd("receipts"))
        self.cmd("unbind")
        self.assertEqual(self.cmd("receipts"), [])
        self.assertEqual(self.cmd("status")["phase"], "paused")

    def inspect_fixture(self):
        registration = {"ok": True, "errors": [], "hooks": {}, "skill": True, "version": "fixture"}
        with (
            patch.object(verify_host.codex, "inspect", return_value=registration),
            patch.object(verify_host, "principal", return_value=test_store.OWNER),
        ):
            return verify_host.check(self.fixture.root, test_store.RUN)

    def observe(self, event, **fields):
        runtime.callback(
            self.fixture.root, dict(hook_event_name=event, session_id="synthetic-owner", **fields)
        )

    def test_terminal_verifier_counts_unattributed_receipts_without_rebinding(self):
        self.cmd("cancel", "--reason", "fixture complete")
        for event in verify_host.hooks.EVENTS:
            child = {"agent_id": "fixture-worker"} if event.startswith("Subagent") else {}
            self.observe(event, **child)
        self.observe("PreToolUse", agent_id="fixture-worker")
        self.cmd("unbind")
        original = self.db.db.read_bytes()
        result = self.inspect_fixture()
        self.assertEqual(result["code"], 3)
        self.assertFalse(result["errors"])
        self.assertFalse(result["ledger"]["bound"])
        for event, row in result["ledger"]["events"].items():
            self.assertEqual((row["main"], row["child"]), (0, 0))
            self.assertEqual(row["unattributed"], 2 if event == "PreToolUse" else 1)
            self.assertIn("unknown attribution", row["evidence"])
            self.assertEqual(row["seq"], result["ledger"]["seq"])
        output = StringIO()
        with redirect_stdout(output):
            verify_host.render(result)
        self.assertIn("0 / 0 / 2", output.getvalue())
        self.assertNotRegex(output.getvalue(), r"\bbind\b")
        self.assertNotIn("fixture-worker", repr(result))
        self.assertEqual(self.db.db.read_bytes(), original)

    def test_nonterminal_verifier_requires_binding(self):
        self.cmd("unbind")
        result = self.inspect_fixture()
        self.assertEqual(result["code"], 2)
        self.assertTrue(any("bind" in error for error in result["errors"]))

    def test_verifier_requires_both_main_reads_after_session_boundary(self):
        tools = ("PreToolUse", "PostToolUse")
        for event in tools:
            self.observe(event, tool_name="Bash")
        self.observe("SessionStart", source="resume")
        boundary = self.cmd("verify")["seq"]
        self.observe("PostToolUse", agent_id="fixture-worker", tool_name="Bash")
        stale = self.inspect_fixture()
        for event in tools:
            self.assertLess(stale["ledger"]["events"][event]["seq"], boundary)
            self.assertTrue(any(event in note for note in stale["pending"]))
        self.observe("PreToolUse", tool_name="Bash")
        half = self.inspect_fixture()
        self.assertFalse(any("PreToolUse" in note for note in half["pending"]))
        self.assertTrue(any("PostToolUse" in note for note in half["pending"]))
        self.observe("PostToolUse", tool_name="Bash")
        fresh = self.inspect_fixture()
        for event in tools:
            self.assertFalse(any(event in note for note in fresh["pending"]))
            self.assertGreaterEqual(fresh["ledger"]["events"][event]["seq"], boundary)


if __name__ == "__main__":
    unittest.main()
