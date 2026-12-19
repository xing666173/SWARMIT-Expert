"""Late vetoes during a dirty generation, and guidance for a new controller."""

import json
from pathlib import Path
from unittest.mock import patch
import unittest

import test_runtime
from swarm_it import controller, runtime, store
from swarm_it.common import SwarmError


class LastWriteCheck(unittest.TestCase):
    def setUp(self):
        self.flow = test_runtime.Workflow()
        self.addCleanup(self.flow.doCleanups)
        self.flow.setUp()
        self.flow.ready()
        self.cmd = self.flow.run_cmd
        self.db = self.flow.store

    def test_late_boundary_while_finishing_projection_blocks_reservation(self):
        # The viewer is observed before a different writer commits a new generation.
        registration = runtime.registration(self.db, "alpha")
        with (
            patch.object(store.Store, "_flush", side_effect=OSError("interrupted")),
            self.assertRaises(OSError),
        ):
            self.cmd("capacity", 2, "--evidence", "new capacity")
        before = self.db.read("alpha")
        publish = store.Store._publish

        def blocked(ledger, db, s, *args, **kwargs):
            result = publish(ledger, db, s, *args, **kwargs)
            ledger.defer_fault("alpha", store.principal(self.flow.actor), boundary=True, compact=False)
            return result

        with (
            patch.object(runtime, "registration", return_value=registration),
            patch.object(store.Store, "_publish", blocked),
            self.assertRaisesRegex(SwarmError, "Readback failed"),
        ):
            self.cmd("reserve", "--slots", 1)
        self.assertEqual(self.db.read("alpha"), before)
        self.assertEqual(self.cmd("verify")["seq"], before["seq"])
        self.assertFalse(self.cmd("watch")["ready"])
        self.assertFalse(self.cmd("preflight")["ok"])
        self.assertEqual(self.cmd("status")["phase"], "paused")

    def test_takeover_guidance_uses_a_command_the_new_controller_can_run(self):
        note = self.flow.home / "subExcel.md"
        note.write_bytes(b"uncommitted edits")
        with self.assertRaisesRegex(SwarmError, "recover --preserve"):
            self.cmd("verify")
        self.flow.actor = "new-controller"
        with self.assertRaisesRegex(SwarmError, "bind --takeover --preserve"):
            self.cmd("bind", "--takeover", "--evidence", "former owner offline")
        self.assertEqual(note.read_bytes(), b"uncommitted edits")
        result = self.cmd("bind", "--takeover", "--preserve", "--evidence", "former owner offline")
        self.assertEqual(result["phase"], "paused")
        self.assertIn("backup", result)
        self.assertEqual(self.db.owner("alpha"), store.principal(self.flow.actor))


class DiagramGenerationTests(unittest.TestCase):
    def setUp(self):
        self.flow = test_runtime.Workflow()
        self.addCleanup(self.flow.doCleanups)
        self.flow.setUp()
        self.cmd = self.flow.run_cmd
        self.reads = []

    def confirm(self):
        return self.cmd("confirm", self.flow.init["fingerprint"], "--evidence", "fixture")

    def revise(self, version):
        plan = json.loads(self.flow.plan.read_bytes())
        plan["version"] = version
        path = self.flow.project / ("review-" + version + ".json")
        path.write_text(json.dumps(plan), encoding="utf8")
        return self.cmd("revise", path, "--reason", "new inputs")

    def interleave(self, read, *actions, since=1):
        original = controller.diagram_issue
        pending = list(actions)

        def concurrent(state, home):
            if state["seq"] >= since:
                self.reads.append(state["seq"])
                self.assertLessEqual(len(self.reads), 2)
                if pending:
                    with patch.object(controller, "diagram_issue", original):
                        pending.pop(0)()
            return original(state, home)

        with patch.object(controller, "diagram_issue", concurrent):
            result = read()
        self.assertFalse(pending)
        self.assertNotIn("diagram_issue", result)
        self.assertNotIn("recover --preserve", str(result))
        return result

    def test_confirm_during_watch_does_not_request_repair(self):
        result = self.interleave(lambda: self.cmd("watch"), self.confirm)
        self.assertEqual(result, self.cmd("watch"))
        self.assertEqual(result["seq"], 2)

    def test_confirm_during_verify_rechecks_both_files_and_page(self):
        result = self.interleave(lambda: self.cmd("verify"), self.confirm)
        self.assertEqual(result, self.cmd("verify"))
        self.assertEqual(result["seq"], 2)
        self.assertEqual(len(result["verified"]), 4)

    def test_pinned_verify_cannot_follow_a_new_plan(self):
        result = self.interleave(lambda: self.cmd("--expect", "1", "verify"), self.confirm)
        self.assertEqual(self.reads, [1])
        self.assertEqual(result["seq"], 1)
        self.assertFalse(result["ok"])
        self.assertFalse(result["verified"])
        self.assertTrue(result["state_changed"])

    def test_second_concurrent_revision_ends_the_verify_retry(self):
        result = self.interleave(lambda: self.cmd("verify"), self.confirm, lambda: self.revise("other"))
        self.assertEqual(self.reads, [1, 2])
        self.assertTrue(result["state_changed"])
        self.assertFalse(result["ok"])
        self.assertEqual(self.cmd("verify")["seq"], 3)

    def test_verify_preserves_conflict_backup_without_retrying(self):
        with patch.object(store.Store, "_flush", side_effect=OSError("interrupted")):
            with self.assertRaisesRegex(OSError, "interrupted"):
                self.cmd("finding", "note", "interrupted projection")
        note = self.flow.home / "progress.md"
        note.write_bytes(b"save this copy")
        result = self.interleave(lambda: self.cmd("verify"), self.confirm)
        self.assertTrue(result["state_changed"])
        self.assertFalse(result["ok"])
        self.assertEqual(self.reads, [2])
        self.assertEqual((Path(result["backup"]) / note.name).read_bytes(), b"save this copy")
        self.assertNotIn("backup", self.cmd("verify"))

    def test_new_revision_during_confirmation_summary_keeps_the_committed_sequence(self):
        result = self.interleave(self.confirm, lambda: self.revise("other"), since=2)
        self.assertEqual(result["seq"], 2)
        self.assertTrue(result["confirmed"])
        self.assertTrue(result["state_changed"])
        self.assertIsNone(result["diagram"])
        self.assertEqual(self.cmd("verify")["seq"], 3)
        self.assertFalse(self.cmd("status")["confirmed"])

    def test_new_revision_during_revision_summary_does_not_replay_the_write(self):
        result = self.interleave(lambda: self.revise("second"), lambda: self.revise("third"), since=2)
        self.assertEqual(result["seq"], 2)
        self.assertEqual(result["version"], "second")
        self.assertTrue(result["state_changed"])
        self.assertIsNone(result["diagram"])
        self.assertEqual(self.cmd("status")["plan"]["version"], "third")
        self.assertEqual(self.cmd("verify")["seq"], 3)

    def test_postcommit_read_failure_keeps_the_acknowledgement_and_hides_the_link(self):
        with patch.object(store.Store, "read", side_effect=OSError("busy")):
            result = self.confirm()
        self.assertEqual(result["seq"], 2)
        self.assertTrue(result["confirmed"])
        self.assertIsNone(result["diagram"])
        self.assertIn("verify", result["diagram_issue"])
        self.assertNotIn("recover", result["diagram_issue"])
        self.assertEqual(self.cmd("verify")["seq"], 2)

    def test_stable_wrong_page_still_requires_separate_repair(self):
        page = self.flow.home / "plan.html"
        page.write_bytes(b"manually changed page")
        for cmd in ("watch", "verify"):
            with self.subTest(cmd=cmd):
                result = self.cmd(cmd)
                self.assertIn("recover --preserve", result["diagram_issue"])
                self.assertNotIn("state_changed", result)
                self.assertEqual(page.read_bytes(), b"manually changed page")

    def test_takeover_summary_does_not_link_a_plan_replaced_by_the_new_owner(self):
        self.flow.actor = "replacement"
        result = self.interleave(
            lambda: self.cmd("bind", "--takeover", "--evidence", "prior controller stopped"),
            lambda: self.revise("taken-over"),
            since=2,
        )
        self.assertTrue(result["state_changed"])
        self.assertIsNone(result["diagram"])
        self.assertEqual(result["seq"], 2)
        self.assertEqual(self.cmd("status")["plan"]["version"], "taken-over")

    def test_pinned_watch_does_not_attach_an_issue_to_a_superseded_page(self):
        result = self.interleave(lambda: self.cmd("--expect", 1, "watch"), self.confirm)
        self.assertEqual(self.reads, [1])
        self.assertEqual(result["seq"], 1)
        self.assertTrue(result["state_changed"])
        self.assertEqual(result["checks"], [])
        self.assertEqual(result["ready"], [])

    def test_failed_final_generation_read_cannot_certify_the_four_files(self):
        with patch.object(store.Store, "read", side_effect=OSError("unavailable")):
            result = self.cmd("verify")
        self.assertEqual(result["seq"], 1)
        self.assertFalse(result["ok"])
        self.assertFalse(result["verified"])
        self.assertNotIn("diagram_issue", result)
        self.assertIn("verify", result["error"])
        self.assertEqual(len(self.cmd("verify")["verified"]), 4)
