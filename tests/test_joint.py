"""Temporary ledgers with synthetic callbacks for mixed invalidation and retries."""

from pathlib import Path
from unittest.mock import Mock, patch

import test_r2_completion
from swarm_it import board, common


class MixedInvalidation(test_r2_completion.MergeWave):
    worker = "P02-A-1"

    def setUp(self):
        url = "http://127.0.0.1:12345/" + "x" * 32 + "/"
        self.enterContext(patch.object(board, "make_server", return_value=Mock(url=url)))
        self.enterContext(patch.object(board, "live_url", return_value=url))
        self.enterContext(patch.object(board, "_marker", return_value=url))
        super().setUp()

    def followup(self):
        result = self.fire("PreToolUse", tool_name="collaboration.followup_task")
        self.assertNotIn("permissionDecision", result["hookSpecificOutput"])
        return self.flow.store.read("alpha")["seq"]

    def reuse(self, *extra):
        agent = "/root/" + self.worker
        self.cmd("start", self.independent, agent, "--subject", self.token(self.worker), *extra)

    def reject(self, fn, *args):
        before = self.flow.store.read("alpha")
        receipts = self.cmd("receipts")
        with self.assertRaises(common.SwarmError):
            fn(*args)
        self.assertEqual(before, self.flow.store.read("alpha"))
        self.assertEqual(receipts, self.cmd("receipts"))

    def assert_pair(self, fresh, reused, worker, spawn, followup):
        a, b = self.row(fresh), self.row(reused)
        self.assertEqual((a["dispatch_kind"], a["dispatch_seq"]), ("spawn", spawn))
        self.assertEqual(a["launch_seen"], self.token(worker))
        self.assertEqual((b["dispatch_kind"], b["dispatch_seq"]), ("followup", followup))
        self.assertNotIn("launch_seen", b)
        self.assertEqual(self.row(self.merged)["status"], "reserved")
        self.assertLess(self.row(self.merged)["dispatch_seq"], self.row(self.merged)["invalidated_seq"])
        for row in (a, b):
            self.assertLess(row["reserved_seq"], row["dispatch_seq"])

    def test_early_followup_stop_survives_a_mixed_invalidation_then_retry(self):
        self.reserve_retry()
        followup, spawn = self.followup(), self.grant()
        self.fire("SubagentStart", child=self.merged)
        self.fire("SubagentStop", child=self.worker)
        self.invalidate()
        self.reject(self.reuse, "--via-message")
        self.cmd("capacity", 1, "--evidence", "finish existing dispatches")
        self.reuse("--via-followup")
        self.assert_pair(self.merged, self.independent, self.merged, spawn, followup)
        self.assertTrue(self.row(self.independent)["host_stopped"])
        self.fire("SubagentStop", child=self.merged)
        self.cmd("stop", self.merged, "--reason", "editor stopped")
        self.cmd("stop", self.independent, "--reason", "checked old worker")
        self.cmd("retry", self.independent, "--reason", "verify a new turn")
        (order,) = self.flow.dispatch()
        self.assertEqual(self.missing(), {order["key"]})

    def test_new_worker_can_exchange_a_complete_bundle_with_an_earlier_followup(self):
        self.reserve_retry()
        spawn, followup = self.grant(), self.followup()
        self.fire("SubagentStart", child=self.independent)
        self.invalidate()
        self.start(self.independent, self.independent)
        self.assert_pair(self.independent, self.merged, self.independent, spawn, followup)
        self.assertEqual(self.missing(), {self.independent})

    def test_complete_batch_registers_only_the_valid_explicit_claims(self):
        self.reserve_retry()
        followup, spawn = self.followup(), self.grant()
        self.fire("SubagentStart", child=self.merged)
        self.invalidate()
        self.cmd("retry", "P01-A-1", "--reason", "new draft")
        (extra,) = self.cmd("reserve", "--slots", 1)["dispatch"]
        other = extra["key"]
        late = self.grant()
        self.fire("SubagentStart", child=other)
        self.reject(self.reuse, "--also", other, "/root/" + self.merged, self.token(self.merged))
        self.reuse("--also", other, "/root/" + other, self.token(other))
        self.assert_pair(self.merged, self.independent, self.merged, spawn, followup)
        self.assertEqual(self.row(other)["dispatch_seq"], late)
        self.assertEqual(self.missing(), {self.independent, other})

    def test_recovery_rejects_a_replacement_permit_after_first_failure(self):
        self.reserve_retry()
        first = self.followup()
        self.invalidate()
        second = self.grant()
        self.fire("SubagentStart", child=self.independent)
        self.reject(self.reuse, "--via-followup")
        self.start(self.independent, self.independent)
        self.assert_pair(self.independent, self.merged, self.independent, second, first)

    def test_recovery_rejects_a_permit_excluding_the_independent_directory(self):
        order = self.reserve_retry()
        note = Path(order["directory"]) / "existing.txt"
        note.write_bytes(b"existing work")
        first = self.followup()
        note.rename(self.flow.project / note.name)
        second = self.grant()
        self.fire("SubagentStart", child=self.independent)
        self.invalidate()
        self.reject(self.reuse, "--via-followup")
        self.start(self.independent, self.independent)
        self.assert_pair(self.independent, self.merged, self.independent, second, first)

    def test_message_never_claims_a_hidden_explicit_permit(self):
        self.reserve_retry()
        seq = self.followup()
        self.invalidate()
        self.fire("PreToolUse", tool_name="collaboration.send_message")
        self.reject(self.reuse)
        self.reuse("--via-message")
        self.assertNotIn("permitted", self.row(self.independent))
        self.assertEqual(self.row(self.merged)["dispatch_seq"], seq)
        self.assertEqual(self.missing(), {self.independent})

    def test_batch_cannot_fill_a_message_slot_with_a_hidden_followup(self):
        self.reserve_retry()
        held = self.followup()
        self.invalidate()
        self.cmd("retry", "P01-A-1", "--reason", "new draft")
        (extra,) = self.cmd("reserve", "--slots", 1)["dispatch"]
        other = extra["key"]
        self.fire("PreToolUse", tool_name="collaboration.send_message")
        spawn = self.grant()
        self.fire("SubagentStart", child=other)
        self.reject(self.reuse, "--also", other, "/root/" + other, self.token(other))
        self.reuse("--via-message")
        self.start(other, other)
        self.assert_pair(other, self.merged, other, spawn, held)
        self.assertNotIn("permitted", self.row(self.independent))
        self.assertEqual(self.missing(), {self.independent, other})

    def test_only_followup_permit_can_move_without_releasing_the_invalidated_slot(self):
        self.reserve_retry()
        seq = self.followup()
        self.invalidate()
        self.reuse("--via-followup")
        self.assertEqual(self.row(self.independent)["dispatch_seq"], seq)
        self.assertNotIn("permitted", self.row(self.merged))
        self.assertEqual(self.row(self.merged)["status"], "reserved")
        self.assertEqual(self.missing(), {self.independent})
