"""CLI dispatch against temporary projects, with synthetic worker callbacks only."""

import unittest
from unittest.mock import patch

import bootstrap  # noqa: F401
import test_batch
import test_review_runtime
from swarm_it import common, runtime


class BatchAudit(unittest.TestCase):
    def setUp(self):
        test_review_runtime.Clock.seconds = 0
        self.enterContext(patch.object(common, "datetime", test_review_runtime.Clock))
        self.wave = test_batch.BatchRegistration()
        self.addCleanup(self.wave.doCleanups)
        self.wave.setUp()
        self.cmd = self.wave.cmd
        self.fire = self.wave.fire

    def missing_stops(self):
        db = self.wave.db
        return {r["key"] for r in runtime.missing_stops(db.read("alpha"), db.receipts("alpha"))}

    def deny_failure(self, key):
        before = self.wave.db.read("alpha")
        receipts = self.cmd("receipts")
        with self.assertRaises(common.SwarmError):
            self.cmd("stop", key, "--not-started", "--reason", "cannot establish failed launch")
        self.wave.assert_unchanged(before)
        self.assertEqual(self.cmd("receipts"), receipts)

    def test_replayed_unregistered_launch_cannot_take_a_new_waves_permit(self):
        (retired,) = self.wave.reserve(1)
        self.wave.grant()
        self.fire("SubagentStart", child="old")
        self.cmd("stop", retired, "--reason", "interrupted before identity registration")
        self.cmd("retry", retired, "--reason", "use a fresh worker")
        a, b = self.wave.reserve(2)
        grants = {self.wave.grant(), self.wave.grant()}
        for worker in ("old", "new-a", "new-b"):
            self.fire("SubagentStart", child=worker)
        before = self.wave.db.read("alpha")
        with self.assertRaises(common.SwarmError):
            self.wave.batch((a, "old"), (b, "new-a"))
        self.wave.assert_unchanged(before)
        self.wave.batch((a, "new-a"), (b, "new-b"))
        rows = self.wave.view()
        self.assertEqual({rows[k]["dispatch_seq"] for k in (a, b)}, grants)
        self.assertEqual(self.missing_stops(), {a, b})

    def test_replay_of_a_start_without_any_reservation_cannot_take_a_later_grant(self):
        self.fire("SubagentStart", child="unrelated")
        a, b = self.wave.reserve(2)
        self.wave.grant()
        self.wave.grant()
        for worker in ("unrelated", "fresh-a", "fresh-b"):
            self.fire("SubagentStart", child=worker)
        before = self.wave.db.read("alpha")
        with self.assertRaises(common.SwarmError):
            self.wave.batch((a, "unrelated"), (b, "fresh-a"))
        self.wave.assert_unchanged(before)
        self.wave.batch((a, "fresh-a"), (b, "fresh-b"))
        self.assertEqual(self.missing_stops(), {a, b})

    def test_launch_failure_does_not_erase_surviving_callbacks(self):
        failed, b, c = self.wave.reserve(3)
        grants = [self.wave.grant() for _ in range(3)]
        for worker in ("c", "b"):
            self.fire("SubagentStart", child=worker)
        self.fire("SubagentStop", child="c")
        self.cmd("stop", failed, "--not-started", "--reason", "first launch failed without a worker")
        self.wave.batch((b, "b"), (c, "c"))
        rows = self.wave.view()
        self.assertEqual(rows[failed]["status"], "stopped")
        self.assertEqual({rows[k]["dispatch_seq"] for k in (failed, b, c)}, set(grants))
        self.assertEqual(self.missing_stops(), {b})
        self.assertTrue(rows[c].get("host_stopped"))
        self.assertFalse(rows[b].get("host_stopped"))

    def test_confirmed_failure_can_retire_a_late_grant_from_the_same_wave(self):
        failed, b, c = self.wave.reserve(3)
        first = self.wave.grant()
        self.fire("SubagentStart", child="b")
        second = self.wave.grant()
        self.fire("SubagentStart", child="c")
        self.deny_failure(failed)
        last = self.wave.grant()
        self.cmd("stop", failed, "--not-started", "--reason", "only two workers launched")
        self.wave.batch((c, "c"), (b, "b"))
        rows = self.wave.view()
        self.assertEqual([rows[k]["dispatch_seq"] for k in (b, c, failed)], [first, second, last])
        self.assertNotIn("launch_seen", rows[failed])
        self.assertEqual(self.missing_stops(), {b, c})

    def test_callback_rotation_keeps_every_launch_after_its_own_grant(self):
        failed, b, c = self.wave.reserve(3)
        grants = [self.wave.grant(), self.wave.grant()]
        self.fire("SubagentStart", child="b")
        grants.append(self.wave.grant())
        self.fire("SubagentStart", child="c")
        self.cmd("stop", failed, "--not-started", "--reason", "host confirmed first launch failed")
        self.wave.batch((c, "c"), (b, "b"))
        rows = self.wave.view()
        self.assertEqual([rows[k]["dispatch_seq"] for k in (failed, b, c)], grants)
        for key in (b, c):
            self.assertGreaterEqual(rows[key]["launch_seq"], rows[key]["dispatch_seq"])
            self.assertEqual(rows[key]["launch_seen"], rows[key]["subject"][:16])

    def test_recovery_does_not_move_a_grant_onto_an_excluded_directory(self):
        a, b = self.wave.reserve(2)
        note = self.wave.flow.home / self.wave.view()[b]["directory"] / "late.txt"
        note.write_bytes(b"old checkpoint")
        first = self.wave.grant()
        self.fire("SubagentStart", child="first")
        note.rename(self.wave.flow.project / "late.txt")
        self.wave.grant()
        self.deny_failure(a)
        self.fire("SubagentStart", child="second")
        self.wave.batch((a, "first"), (b, "second"))
        self.assertEqual(self.wave.view()[a]["dispatch_seq"], first)

    def test_no_callback_transfer_across_disjoint_reservation_windows(self):
        (a,) = self.wave.reserve(1)
        self.wave.grant()
        self.fire("SubagentStart", child="started")
        (b,) = self.wave.reserve(1)
        self.wave.grant()
        self.deny_failure(a)
        self.cmd("stop", b, "--not-started", "--reason", "no second worker")
        self.wave.batch((a, "started"))
        self.cmd("report", a, "--current", "working", "--next", "submit", as_child="started")
        self.deny_failure(a)
        self.fire("SubagentStop", child="started")
        self.assertFalse(self.missing_stops())

    def test_failure_requires_an_active_empty_spawn_reservation(self):
        a, b, unused = self.wave.reserve(3)
        self.deny_failure(a)
        self.wave.grant()
        self.wave.grant("followup_task")
        self.deny_failure(b)
        folder = self.wave.flow.home / self.wave.view()[a]["directory"]
        note = folder / "partial.txt"
        note.write_bytes(b"work already started")
        self.deny_failure(a)
        note.rename(self.wave.flow.project / "partial.txt")
        self.cmd("pause", "--reason", "check all reservations")
        self.deny_failure(a)
        self.deny_failure(unused)
        self.assertEqual(self.wave.view()[unused]["status"], "pending")
        for key in (a, b):
            self.cmd("stop", key, "--reason", "verified interruption")
        self.cmd("resume", "--evidence", "confirmed workers stopped")
        self.deny_failure(unused)

    def test_unpaired_followup_cannot_absorb_a_launch(self):
        (prior,) = self.wave.flow.dispatch()
        self.wave.flow.finish(prior)
        a, b = self.wave.reserve(2)
        self.wave.grant()
        self.wave.grant("followup_task")
        self.fire("SubagentStart", child="fresh")
        self.deny_failure(a)
        self.wave.batch((a, "fresh"), (b, prior["key"]))
        self.assertEqual(self.missing_stops(), {a, b})

    def test_message_then_explicit_followup_pairs_only_its_own_early_stop(self):
        (old,) = self.wave.flow.dispatch()
        self.wave.flow.finish(old)
        worker = old["key"]
        a, b = self.wave.reserve(2)
        self.fire("PreToolUse", tool_name="collaboration.send_message")
        self.wave.grant()
        self.fire("SubagentStart", child="fresh")
        before = self.wave.db.read("alpha")
        with self.assertRaises(common.SwarmError):
            self.wave.batch((a, worker), (b, "fresh"))
        self.wave.assert_unchanged(before)
        self.wave.batch((a, worker))
        self.wave.batch((b, "fresh"))
        self.assertEqual(self.missing_stops(), {a, b})
        for key in (a, b):
            self.cmd("stop", key, "--reason", "verified interruption")
            self.cmd("retry", key, "--reason", "new output")
        c, d = self.wave.reserve(2)
        self.fire("SubagentStop", child="fresh")
        first = self.wave.grant("followup_task")
        self.fire("SubagentStop", child="fresh")
        self.fire("SubagentStop", child=worker)
        last = self.wave.grant("followup_task")
        before = self.wave.db.read("alpha")
        with self.assertRaises(common.SwarmError):
            self.wave.batch((d, worker), (c, worker))
        self.wave.assert_unchanged(before)
        self.wave.batch((d, worker), (c, "fresh"))
        rows = self.wave.view()
        self.assertEqual((rows[c]["dispatch_seq"], rows[d]["dispatch_seq"]), (first, last))
        self.assertEqual(self.missing_stops(), {d})
        self.fire("SubagentStop", child=worker)
        self.assertFalse(self.missing_stops())


if __name__ == "__main__":
    unittest.main()
