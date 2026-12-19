"""First-release storage and completed-worker handover. All host events are fixtures."""

from pathlib import Path
import unittest

import test_review_recovery
import test_runtime
import test_store
from swarm_it import common, model, records, runtime
from swarm_it.store import principal


class LegacyProjectionTests(unittest.TestCase):
    def setUp(self):
        self.flow = test_review_recovery.RecoveryTests()
        self.addCleanup(self.flow.doCleanups)
        self.flow.setUp()
        self.cmd = self.flow.cmd
        self.db = self.flow.db
        self.home = self.flow.home
        self.note = self.flow.note

    def first_release(self, *, terminal=False):
        # v0.1.0 discarded bare CR, but preserved LF in CRLF pairs.
        self.cmd("finding", "legacy", "left\rright\r\nnext")
        if terminal:
            self.cmd("cancel", "--reason", "fixture closed")
        with self.db.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            for filename in ("findings.md", "progress.md"):
                path = self.home / filename
                data = path.read_bytes()
                self.assertIn(b"left / right / next", data)
                old = data.replace(b"left / right / next", b"leftright / next")
                path.write_bytes(old)
                db.execute(
                    "UPDATE projections SET sha=? WHERE run=? AND filename=?",
                    (common.digest(old), test_store.RUN, filename),
                )
            db.commit()

    def test_terminal_readers_preserve_exact_legacy_files_and_receipt_hash(self):
        self.first_release(terminal=True)
        self.flow.observe("PreToolUse", tool_name="Bash")
        before = self.flow.fixture.projections()
        raw = self.db.db.read_bytes()
        result = self.cmd("verify", actor="different-owner")
        self.assertEqual(result["verified"], {name: common.digest(before[name]) for name in records.NAMES})
        self.assertEqual(self.cmd("watch", actor="")["checks"], [])
        report = test_review_recovery.verify_host.local(self.flow.fixture.root, test_store.RUN)
        self.assertFalse(report["errors"])
        self.assertEqual(report["events"]["PreToolUse"]["evidence"], "Current readback")
        self.assertEqual(self.db.db.read_bytes(), raw)
        self.assertIsNone(self.cmd("recover", "--preserve")["backup"])
        self.assertEqual(self.flow.fixture.projections(), before)

    def test_takeover_upgrades_only_the_new_generation_and_preserves_the_plan(self):
        self.first_release()
        status = self.cmd("status")
        result = self.cmd(
            "bind", "--takeover", "--evidence", "old controller finished", actor="different-owner"
        )
        self.assertEqual(result["seq"], status["seq"] + 1)
        self.assertEqual(result["fingerprint"], status["fingerprint"])
        self.assertNotIn("backup", result)
        self.assertIn(b"left / right / next", self.note.read_bytes())
        self.cmd("verify")
        self.assertFalse((self.home / "backups").exists())

    def test_legacy_generation_rejects_mixed_bytes_and_recovers_only_edited_files(self):
        self.first_release()
        old = self.note.read_bytes()
        edited = old.replace(b"leftright / next", b"left / right / next")
        self.note.write_bytes(edited)
        for command in ("verify", "watch"):
            with self.assertRaisesRegex(common.SwarmError, "findings.md"):
                self.cmd(command)
        self.assertFalse((self.home / "backups").exists())
        result = self.cmd("recover", "--preserve")
        backup = Path(result["backup"])
        self.assertEqual([p.name for p in backup.iterdir()], [self.note.name])
        self.assertEqual((backup / self.note.name).read_bytes(), edited)
        self.assertEqual(self.note.read_bytes(), old)
        self.cmd("verify")

    def test_old_rendering_alone_is_never_accepted_as_a_new_generation(self):
        self.cmd("finding", "current", "left\rright")
        self.note.write_bytes(self.note.read_bytes().replace(b"left / right", b"leftright"))
        with self.assertRaisesRegex(common.SwarmError, "findings.md"):
            self.cmd("verify")
        self.assertTrue(
            test_review_recovery.verify_host.local(self.flow.fixture.root, test_store.RUN)["errors"]
        )

    def test_missing_digest_disables_legacy_matching_for_the_whole_generation(self):
        self.first_release()
        with self.db.connect() as db:
            db.execute("DELETE FROM projections WHERE run=? AND filename='task_plan.md'", (test_store.RUN,))
        with self.assertRaisesRegex(common.SwarmError, "findings.md.*progress.md"):
            self.cmd("verify")
        self.assertFalse((self.home / "backups").exists())


class LegacyReceiptTests(unittest.TestCase):
    def setUp(self):
        self.flow = test_runtime.Workflow()
        self.addCleanup(self.flow.doCleanups)
        self.flow.setUp()
        self.flow.ready()
        self.cmd = self.flow.run_cmd
        self.fire = self.flow.fire
        self.db = self.flow.store
        (original,) = self.flow.dispatch()
        self.flow.finish(original)
        self.worker = original["key"]
        self.subject = self.cmd("identify", as_child=self.worker)["subject"]
        with self.db.edit("alpha", owner=principal(self.flow.actor)) as (s, *_):
            row = model.lookup(s, self.worker)
            for field in ("host_stop_seq", "launch_seq", "reserved_seq"):
                row.pop(field, None)
            self.original = row.copy()
        self.stop = next(r for r in self.cmd("receipts") if r["event"] == "SubagentStop")
        (job,) = self.cmd("reserve", "--slots", 1)["dispatch"]
        self.key = job["key"]

    def grant(self):
        result = self.fire("PreToolUse", tool_name="collaboration.followup_task")
        self.assertNotIn("permissionDecision", result["hookSpecificOutput"])
        return self.cmd("verify")["seq"]

    def start(self):
        self.cmd("start", self.key, "/root/" + self.worker, "--subject", self.subject)

    def test_completed_worker_keeps_both_stops_when_new_turn_finishes_before_binding(self):
        grant = self.grant()
        self.fire("SubagentStop", child=self.worker)
        receipts = self.cmd("receipts")
        self.start()
        state = self.db.read("alpha")
        self.assertEqual(model.lookup(state, self.worker), self.original)
        self.assertEqual(self.cmd("receipts"), receipts)
        new = model.lookup(state, self.key)
        self.assertEqual(new["dispatch_seq"], grant)
        self.assertGreater(new["host_stop_seq"], self.stop["seq"])
        self.assertFalse(list(runtime.missing_stops(state, self.db.receipts("alpha"))))

    def test_stop_before_new_grant_cannot_be_assigned_to_new_work(self):
        self.fire("SubagentStop", child=self.worker)
        self.grant()
        before = self.db.read("alpha")
        with self.assertRaises(common.SwarmError):
            self.start()
        self.assertEqual(self.db.read("alpha"), before)
        self.fire("SubagentStop", child=self.worker)
        self.start()
        self.assertTrue(model.lookup(self.db.read("alpha"), self.key).get("host_stopped"))

    def test_new_batch_can_mix_old_worker_with_fresh_launch(self):
        (other,) = self.cmd("reserve", "--slots", 1)["dispatch"]
        grant = self.grant()
        self.fire("SubagentStop", child=self.worker)
        self.fire("PreToolUse", tool_name="collaboration.spawn_agent")
        self.fire("SubagentStart", child="new-worker")
        subject = self.cmd("identify", as_child="new-worker")["subject"]
        self.cmd(
            "start",
            other["key"],
            "/root/new-worker",
            "--subject",
            subject,
            "--also",
            self.key,
            "/root/" + self.worker,
            self.subject,
        )
        state = self.db.read("alpha")
        self.assertEqual(model.lookup(state, self.worker), self.original)
        self.assertEqual(model.lookup(state, self.key)["dispatch_seq"], grant)
        self.assertEqual(
            [r["key"] for r in runtime.missing_stops(state, self.db.receipts("alpha"))], [other["key"]]
        )
