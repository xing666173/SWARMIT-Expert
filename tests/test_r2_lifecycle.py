"""Task lifecycle checks with in-memory plans and synthetic worker records."""

import copy
import unittest

import test_model
from swarm_it import model, quality
from swarm_it.common import SwarmError
from swarm_it.records import plan_hash


class LifecycleReview(unittest.TestCase):
    key = "P01-A-1"
    files = [{"path": "result.txt"}]

    def test_hold_preserves_correction_and_does_not_resolve_an_earlier_blocker(self):
        state = test_model.started()
        row = model.lookup(state, self.key)
        model.report(state, self.key, "checked", "wait", done=row["total"], blocker="missing input")
        cid = model.correct(state, self.key, "R1: confirm input")
        model.pause(state, "verify host")
        model.report(state, self.key, "saved", "wait", hold=True, ack="received", ack_id=cid)
        model.report(state, self.key, "still saved", "wait", hold=True)
        model.resume(state, "verified")
        self.assertEqual((row["status"], row["blocker"]), ("correcting", "missing input"))
        with self.assertRaises(SwarmError):
            model.submit(state, self.key, self.files, "still blocked")
        model.report(state, self.key, "input available", "submit", evidence="compared against R1")
        self.assertEqual((row["status"], row["blocker"]), ("correcting", ""))
        model.submit(state, self.key, self.files, "verified")
        model.review(state, self.key, True, "checked independently")
        self.assertEqual(row["corrections"][0]["retest"], "checked independently")

    def test_new_blocker_during_hold_survives_repeated_pause_and_ordered_acknowledgements(self):
        state = test_model.started()
        for instruction in ("R1 first", "R1 second"):
            model.correct(state, self.key, instruction)
        model.pause(state, "verify")
        model.report(state, self.key, "saved", "wait", hold=True, ack="one", ack_id="C1")
        model.pause(state, "still verifying")
        model.report(state, self.key, "saved", "wait", hold=True, blocker="new blocker")
        model.resume(state, "ready")
        row = model.lookup(state, self.key)
        self.assertEqual((row["status"], row["blocker"]), ("blocked", "new blocker"))
        before = copy.deepcopy(state)
        with self.assertRaises(SwarmError):
            model.report(state, self.key, "late", "ignore", ack="duplicate", ack_id="C1")
        self.assertEqual(state, before)
        model.report(state, self.key, "working", "verify", ack="two", ack_id="C2")
        self.assertEqual((row["status"], row["blocker"]), ("correcting", ""))
        self.assertEqual([c["ack"] for c in row["corrections"]], ["one", "two"])

    def test_empty_explicit_report_fields_cannot_clear_blocker_or_consume_an_ack(self):
        for fields in (
            {"blocker": ""},
            {"ack": ""},
            {"ack_id": ""},
            {"evidence": ""},
            {"ack": "received", "ack_id": "C1", "evidence": ""},
        ):
            with self.subTest(fields=fields):
                state = test_model.started()
                model.report(state, self.key, "waiting", "check", blocker="still blocked")
                if fields.get("ack"):
                    model.correct(state, self.key, "R1 fix")
                before = copy.deepcopy(state)
                with self.assertRaises(SwarmError):
                    model.report(state, self.key, "progress", "verify", done=1, **fields)
                self.assertEqual(state, before)

    def test_old_round_messages_do_not_touch_reused_correction_id(self):
        state = test_model.started()
        model.correct(state, self.key, "old instruction")
        model.stop(state, self.key, "interrupted")
        new = quality.retry(state, self.key, "new worker")
        self.assertIn(new, model.reserve(state, 3))
        model.start(state, new["key"], "new agent")
        self.assertEqual(model.correct(state, new["key"], "new instruction"), "C1")
        before = copy.deepcopy(state)
        for attempt in (
            lambda: model.report(state, self.key, "late", "submit", ack_id="C1", ack="old"),
            lambda: model.correct(state, self.key, "late correction"),
            lambda: model.stop(state, self.key, "late stop"),
            lambda: model.submit(state, self.key, self.files, "late proof"),
            lambda: quality.retry(state, self.key, "duplicate retry"),
        ):
            with self.assertRaises(SwarmError):
                attempt()
            self.assertEqual(state, before)
        model.report(state, new["key"], "working", "verify", ack_id="C1", ack="new")
        self.assertEqual(new["corrections"][0]["ack"], "new")
        self.assertFalse(model.lookup(state, self.key)["corrections"][0]["ack"])

    def invalidated_merge(self, *, start=True):
        state = test_model.started(workers=3)
        sources = [self.key, "P01-B-1"]
        for key in sources:
            model.report(state, key, "ready", "submit", done=model.lookup(state, key)["total"])
            model.submit(state, key, self.files, "candidate")
            model.review(state, key, True, "checked")
        # Source file integrity is tested separately. Here the input is a reviewed pair.
        model.add_row(
            state,
            model.task_for(state, "P01"),
            dict(id="C", tool="merge", checks=["compare"], reason="complementary"),
            sources,
        )
        (merged,) = model.reserve(state, 1)
        if start:
            model.start(state, merged["key"], "editor")
            model.report(state, merged["key"], "ready", "submit", done=1)
        model.review(state, self.key, False, "source recheck failed")
        self.assertEqual(merged["invalid_source"], self.key)
        return state, merged

    def test_invalidated_reservation_cannot_be_started(self):
        state, merged = self.invalidated_merge(start=False)
        before = copy.deepcopy(state)
        with self.assertRaises(SwarmError):
            model.start(state, merged["key"], "late editor")
        self.assertEqual(state, before)
        model.stop(state, merged["key"], "verified no launch")
        self.assertEqual(merged["status"], "superseded")

    def test_revision_requires_stop_for_a_paused_invalidated_merge(self):
        state, merged = self.invalidated_merge()
        model.stop(state, "P02-A-1", "verified stopped")
        model.pause(state, "verify")
        model.report(state, merged["key"], "saved", "wait", hold=True)
        revised = dict(test_model.sample_plan(), version="V2")
        before = copy.deepcopy(state)
        with self.assertRaises(SwarmError):
            model.revise(state, revised, "source still invalid")
        self.assertEqual(state, before)
        model.stop(state, merged["key"], "verified editor stopped")
        model.revise(state, revised, "new scope")
        self.assertEqual(state["phase"], "draft")

    def test_invalidated_work_only_accepts_safe_pause_and_stop(self):
        state, merged = self.invalidated_merge()
        key = merged["key"]
        before = copy.deepcopy(state)
        for attempt in (
            lambda: model.correct(state, key, "continue with invalid input"),
            lambda: model.report(state, key, "continue", "submit"),
            lambda: model.submit(state, key, self.files, "outdated input"),
        ):
            with self.assertRaises(SwarmError):
                attempt()
            self.assertEqual(state, before)
        model.stop(state, key, "editor stopped")
        self.assertEqual(merged["status"], "superseded")

    def test_invalidated_merge_does_not_restart_or_release_its_slot_until_stop(self):
        state, merged = self.invalidated_merge()
        other = model.lookup(state, "P02-A-1")
        model.pause(state, "verify")
        for row in (other, merged):
            model.report(state, row["key"], "saved", "wait", hold=True)
        model.resume(state, "valid work can continue")
        self.assertEqual(other["status"], "running")
        self.assertEqual(merged["status"], "paused")
        self.assertIn("stop", merged["next"])
        self.assertEqual(sum(r["status"] in model.LIVE for r in model.current(state)), 2)
        model.pause(state, "revision requested")
        model.report(state, other["key"], "saved", "wait", hold=True)
        revised = dict(test_model.sample_plan(), version="V2")
        before = copy.deepcopy(state)
        with self.assertRaises(SwarmError):
            model.revise(state, revised, "cannot retire the invalidated worker yet")
        with self.assertRaises(SwarmError):
            model.cancel(state, "worker not stopped")
        self.assertEqual(state, before)
        model.stop(state, merged["key"], "verified editor stopped")
        self.assertEqual(merged["status"], "superseded")
        model.stop(state, other["key"], "verified other worker stopped")
        model.revise(state, revised, "new scope")
        with self.assertRaises(SwarmError):
            model.confirm(state, plan_hash(state["original"]), "old scope")
        model.confirm(state, plan_hash(revised), "new scope approved")
        self.assertTrue(model.reserve(state, 1))
