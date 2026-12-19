"""Synthetic host events for overlapping reservations, shrinking and worker reuse."""

import unittest
from pathlib import Path
from unittest.mock import patch

import bootstrap  # noqa: F401
import test_review_runtime
import test_runtime
from swarm_it import common, runtime


class DispatchReview(unittest.TestCase):
    def setUp(self):
        # Simultaneous timestamps must not erase the order of committed grants.
        test_review_runtime.Clock.seconds = 0
        self.enterContext(patch.object(common, "datetime", test_review_runtime.Clock))
        self.flow = test_runtime.Workflow()
        self.addCleanup(self.flow.doCleanups)
        self.flow.setUp()
        self.flow.ready()
        self.cmd = self.flow.run_cmd
        self.fire = self.flow.fire

    def reserve(self, count):
        return self.cmd("reserve", "--slots", count)["dispatch"]

    def pre(self, tool="spawn_agent"):
        response = self.fire("PreToolUse", tool_name="collaboration" + tool)
        return response["hookSpecificOutput"].get("permissionDecision")

    def start(self, order, worker):
        token = self.cmd("identify", as_child=worker)["subject"]
        self.cmd("start", order["key"], "/root/" + worker, "--subject", token)

    def rows(self):
        return {row["key"]: row for row in self.flow.store.read("alpha")["rows"]}

    def idle_worker(self):
        (first,) = self.flow.dispatch()
        self.flow.finish(first)
        return first["key"]

    def test_failed_launch_releases_excess_after_shrink(self):
        first, second, third = self.reserve(3)
        self.assertIsNone(self.pre())
        self.cmd("capacity", 1, "--evidence", "drain unconfirmed dispatch")
        self.assertEqual(self.pre(), "deny")
        self.cmd("stop", first["key"], "--reason", "confirmed launch failed")
        self.assertEqual(self.rows()[second["key"]]["status"], "reserved")
        self.assertEqual(self.rows()[third["key"]]["status"], "pending")
        self.assertIsNone(self.pre())
        self.fire("SubagentStart", child="survivor")
        self.start(second, "survivor")
        self.assertEqual(self.pre(), "deny")

    def test_pause_preserves_unverifiable_reservations_but_releases_empty_one(self):
        missing, unreadable, empty = self.reserve(3)
        Path(missing["directory"]).rmdir()
        denied = Path(unreadable["directory"])
        original = Path.iterdir

        def inspect_directory(folder):
            if folder == denied:
                raise PermissionError("fixture: inaccessible work folder")
            return original(folder)

        with patch.object(Path, "iterdir", inspect_directory):
            self.cmd("pause", "--reason", "save and reconcile uncertain launches")
        rows = self.rows()
        self.assertEqual(rows[empty["key"]]["status"], "pending")
        for order in (missing, unreadable):
            self.assertEqual(rows[order["key"]]["status"], "reserved")
        with self.assertRaises(common.SwarmError):
            self.cmd("resume", "--evidence", "still uncertain")
        for order in (missing, unreadable):
            self.cmd("stop", order["key"], "--reason", "no worker, preserve old files")
        self.cmd("resume", "--evidence", "verified both idle")
        self.assertEqual(self.reserve(1)[0]["key"], empty["key"])

    def test_failed_dispatch_in_returned_order_cannot_strand_last_slot(self):
        first, independent, last = self.reserve(3)
        self.assertIsNone(self.pre())
        self.fire("SubagentStart", child="first")
        self.start(first, "first")
        self.assertIsNone(self.pre())
        self.cmd("stop", independent["key"], "--reason", "host cannot launch second worker")
        self.assertIsNone(self.pre())
        self.fire("SubagentStart", child="last")
        self.start(last, "last")
        self.assertEqual(self.rows()[last["key"]]["status"], "running")
        self.assertEqual(self.pre(), "deny")

    def test_message_reuse_cannot_open_an_extra_slot_during_drain(self):
        worker = self.idle_worker()
        new, reuse = self.reserve(2)
        self.assertIsNone(self.pre())
        self.fire("SubagentStart", child="new")
        self.cmd("capacity", 1, "--evidence", "only the outstanding launch fits")
        self.assertIsNone(self.pre("send_message"))
        before = self.rows()
        with self.assertRaises(common.SwarmError):
            self.start(reuse, worker)
        self.assertEqual(self.rows(), before)
        self.start(new, "new")
        self.assertEqual(self.rows()[reuse["key"]]["status"], "pending")
        self.cmd("capacity", 2, "--evidence", "one more slot")
        (reuse,) = self.reserve(1)
        self.assertIsNone(self.pre("send_message"))
        self.start(reuse, worker)
        self.assertEqual(self.rows()[reuse["key"]]["status"], "running")

    def test_message_reuse_requires_a_verified_open_directory(self):
        worker = self.idle_worker()
        (order,) = self.reserve(1)
        note = Path(order["directory"]) / "unfinished.txt"
        note.write_bytes(b"unknown origin")
        self.assertEqual(self.pre("followup_task"), "deny")
        self.assertIsNone(self.pre("send_message"))
        with self.assertRaises(common.SwarmError):
            self.start(order, worker)
        self.assertEqual(note.read_bytes(), b"unknown origin")
        self.assertEqual(self.rows()[order["key"]]["status"], "reserved")

    def test_preexisting_output_cannot_borrow_another_orders_grant(self):
        clean, dirty = self.reserve(2)
        note = Path(dirty["directory"]) / "unverified.txt"
        note.write_bytes(b"predates the grant")
        self.assertIsNone(self.pre())
        self.fire("SubagentStart", child="fresh")
        before = self.rows()
        with self.assertRaises(common.SwarmError):
            self.start(dirty, "fresh")
        self.assertEqual(self.rows(), before)
        self.start(clean, "fresh")
        self.assertEqual(self.pre(), "deny")
        self.assertEqual(note.read_bytes(), b"predates the grant")

    def test_preexisting_output_cannot_borrow_a_followup_grant(self):
        worker = self.idle_worker()
        dirty, clean = self.reserve(2)
        note = Path(dirty["directory"]) / "unverified.txt"
        note.write_bytes(b"predates the followup")
        self.assertIsNone(self.pre("followup_task"))
        with self.assertRaises(common.SwarmError):
            self.start(dirty, worker)
        self.start(clean, worker)
        self.assertEqual(note.read_bytes(), b"predates the followup")

    def test_granted_followup_can_be_identified_during_drain(self):
        worker = self.idle_worker()
        new, reuse = self.reserve(2)
        self.assertIsNone(self.pre())
        self.assertIsNone(self.pre("followup_task"))
        self.fire("SubagentStart", child="new")
        note = Path(reuse["directory"]) / "checkpoint.txt"
        note.write_bytes(b"existing followup")
        self.cmd("capacity", 1, "--evidence", "already started workers can finish")
        self.start(reuse, worker)
        self.start(new, "new")
        self.assertEqual(self.rows()[reuse["key"]]["dispatch_kind"], "followup")
        self.assertEqual(self.rows()[new["key"]]["dispatch_kind"], "spawn")
        self.assertEqual(note.read_bytes(), b"existing followup")
        self.assertEqual(self.pre(), "deny")

    def test_grant_cannot_move_to_a_reservation_created_after_it(self):
        (first,) = self.reserve(1)
        self.assertIsNone(self.pre())
        (second,) = self.reserve(1)
        self.fire("SubagentStart", child="fresh")
        before = self.rows()
        with self.assertRaises(common.SwarmError):
            self.start(second, "fresh")
        self.assertEqual(self.rows(), before)
        self.start(first, "fresh")
        self.assertIsNone(self.pre())
        self.fire("SubagentStart", child="next")
        self.start(second, "next")

    def test_newer_reservation_cannot_absorb_pending_grant_when_reusing_a_worker(self):
        worker = self.idle_worker()
        (first,) = self.reserve(1)
        self.assertIsNone(self.pre())
        (second,) = self.reserve(1)
        self.assertIsNone(self.pre("send_message"))
        before = self.rows()
        with self.assertRaises(common.SwarmError):
            self.start(first, worker)
        self.assertEqual(self.rows(), before)
        self.start(second, worker)
        self.fire("SubagentStart", child="new")
        self.start(first, "new")

    def test_launch_order_reversed_across_grants_keeps_reservation_boundaries(self):
        (first,) = self.reserve(1)
        self.assertIsNone(self.pre())
        early = self.flow.store.read("alpha")["seq"]
        (last,) = self.reserve(1)
        self.assertIsNone(self.pre())
        late = self.flow.store.read("alpha")["seq"]
        self.fire("SubagentStart", child="last")
        self.fire("SubagentStart", child="first")
        self.start(last, "last")
        self.start(first, "first")
        self.assertEqual(self.rows()[first["key"]]["dispatch_seq"], early)
        self.assertEqual(self.rows()[last["key"]]["dispatch_seq"], late)

    def test_mixed_reversed_launches_do_not_strand_a_later_reservation(self):
        worker = self.idle_worker()
        self.cmd("review", worker, "fail", "--evidence", "new evidence")
        self.cmd("retry", worker, "--reason", "restore three independent slots")
        reuse, first = self.reserve(2)
        self.assertIsNone(self.pre())
        early = self.flow.store.read("alpha")["seq"]
        (last,) = self.reserve(1)
        self.assertIsNone(self.pre("followup_task"))
        self.assertIsNone(self.pre())
        late = self.flow.store.read("alpha")["seq"]
        self.fire("SubagentStart", child="last")
        self.fire("SubagentStart", child="first")
        self.start(first, "first")
        self.start(last, "last")
        self.start(reuse, worker)
        self.assertEqual(self.rows()[first["key"]]["dispatch_seq"], early)
        self.assertEqual(self.rows()[last["key"]]["dispatch_seq"], late)
        self.assertEqual(self.rows()[reuse["key"]]["dispatch_kind"], "followup")

    def test_followup_can_register_before_both_new_workers_across_batches(self):
        worker = self.idle_worker()
        self.cmd("review", worker, "fail", "--evidence", "new evidence")
        self.cmd("retry", worker, "--reason", "restore three independent slots")
        reuse, first = self.reserve(2)
        self.assertIsNone(self.pre())
        early = self.flow.store.read("alpha")["seq"]
        (last,) = self.reserve(1)
        self.assertIsNone(self.pre())
        late = self.flow.store.read("alpha")["seq"]
        self.assertIsNone(self.pre("followup_task"))
        self.start(reuse, worker)
        self.fire("SubagentStart", child="last")
        self.fire("SubagentStart", child="first")
        self.start(last, "last")
        self.start(first, "first")
        self.assertEqual(self.rows()[first["key"]]["dispatch_seq"], early)
        self.assertEqual(self.rows()[last["key"]]["dispatch_seq"], late)
        self.assertEqual(self.rows()[reuse["key"]]["dispatch_kind"], "followup")

    def test_stop_after_early_followup_cannot_certify_both_turns(self):
        (first,) = self.flow.dispatch()
        worker = first["key"]
        self.cmd("stop", worker, "--reason", "host interrupted, waiting for receipt")
        (second,) = self.reserve(1)
        self.assertIsNone(self.pre("followup_task"))
        self.fire("SubagentStop", child=worker)
        before = self.rows()
        with self.assertRaises(common.SwarmError):
            self.start(second, worker)
        self.assertEqual(self.rows(), before)
        self.cmd("stop", second["key"], "--reason", "confirmed premature followup failed")
        (third,) = self.reserve(1)
        self.assertIsNone(self.pre("followup_task"))
        self.start(third, worker)
        ledger = self.flow.store
        self.assertEqual(
            [r["key"] for r in runtime.missing_stops(ledger.read("alpha"), ledger.receipts("alpha"))],
            [third["key"]],
        )

    def test_stop_received_before_launch_does_not_certify_a_new_worker(self):
        (order,) = self.reserve(1)
        self.assertIsNone(self.pre())
        self.fire("SubagentStop", child="new")
        self.fire("SubagentStart", child="new")
        self.start(order, "new")
        self.assertFalse(self.rows()[order["key"]].get("host_stopped"))
        ledger = self.flow.store
        self.assertEqual(
            [r["key"] for r in runtime.missing_stops(ledger.read("alpha"), ledger.receipts("alpha"))],
            [order["key"]],
        )
        self.fire("SubagentStop", child="new")
        self.assertFalse(list(runtime.missing_stops(ledger.read("alpha"), ledger.receipts("alpha"))))
