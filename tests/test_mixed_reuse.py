"""Synthetic message wakeups, explicit followups and spawns on a temporary ledger."""

import unittest
from contextlib import redirect_stderr
from io import StringIO
from unittest.mock import patch

import bootstrap  # noqa: F401
import test_batch
import test_review_runtime
from swarm_it import common, runtime


class MixedReuse(unittest.TestCase):
    def setUp(self):
        test_review_runtime.Clock.seconds = 0
        self.enterContext(patch.object(common, "datetime", test_review_runtime.Clock))
        self.wave = test_batch.BatchRegistration()
        self.addCleanup(self.wave.doCleanups)
        self.wave.setUp()
        self.cmd = self.wave.cmd
        self.fire = self.wave.fire
        self.db = self.wave.db
        self.explicit, self.message = [order["key"] for order in self.wave.flow.dispatch(2)]
        for worker in (self.explicit, self.message):
            self.fire("SubagentStop", child=worker)
            self.cmd("stop", worker, "--reason", "verified interruption")
            self.cmd("retry", worker, "--reason", "new folder")

    def missing(self):
        return {r["key"] for r in runtime.missing_stops(self.db.read("alpha"), self.db.receipts("alpha"))}

    def begin_wave(self):
        self.m, self.f, self.n = self.wave.reserve(3)
        self.spawn = self.wave.grant()
        self.permit = self.wave.grant("followup_task")
        self.fire("PreToolUse", tool_name="collaboration.send_message")
        self.fire("SubagentStart", child="new")
        self.fire("SubagentStop", child=self.explicit)
        self.fire("SubagentStop", child="new")

    def reject(self, *entries, flags=(), reason=""):
        before = self.db.read("alpha")
        receipts = self.cmd("receipts")
        with self.assertRaisesRegex(common.SwarmError, reason):
            self.wave.batch(*entries, flags=flags)
        self.wave.assert_unchanged(before)
        self.assertEqual(self.cmd("receipts"), receipts)

    def verify_wave(self):
        rows = self.wave.view()
        self.assertEqual(
            (rows[self.n]["dispatch_kind"], rows[self.n]["dispatch_seq"]), ("spawn", self.spawn)
        )
        self.assertEqual(
            (rows[self.f]["dispatch_kind"], rows[self.f]["dispatch_seq"]), ("followup", self.permit)
        )
        for key in (self.f, self.n):
            self.assertGreaterEqual(rows[key]["host_stop_seq"], rows[key]["dispatch_seq"])
        for field in ("permitted", "launch_seen", "host_stop_seq"):
            self.assertNotIn(field, rows[self.m])
        self.assertEqual(self.missing(), {self.m})
        self.fire("SubagentStop", child=self.message)
        self.assertFalse(self.missing())

    def test_unmarked_message_cannot_take_another_workers_explicit_permit(self):
        self.begin_wave()
        self.reject((self.m, self.message), reason="--via-message")
        self.wave.batch((self.m, self.message), flags=("--via-message",))
        self.wave.batch((self.n, "new"), (self.f, self.explicit))
        self.verify_wave()

    def test_explicit_first_preserves_both_early_stops_and_the_message_slot(self):
        self.begin_wave()
        self.wave.batch((self.f, self.explicit), flags=("--via-followup",))
        self.wave.batch((self.n, "new"))
        self.wave.batch((self.m, self.message))
        self.verify_wave()

    def test_message_stopped_before_registration_cannot_take_a_permit_or_certify_a_turn(self):
        self.begin_wave()
        self.fire("SubagentStop", child=self.message)
        self.reject((self.m, self.message))
        self.reject((self.m, self.message), flags=("--via-message",), reason="SubagentStop")
        self.wave.batch((self.f, self.explicit), flags=("--via-followup",))
        self.wave.batch((self.n, "new"))
        self.reject((self.m, self.message), reason="SubagentStop")
        self.cmd("stop", self.m, "--reason", "message worker verified idle")
        self.cmd("retry", self.m, "--reason", "fresh worker required")
        (key,) = self.wave.reserve(1)
        self.wave.grant()
        self.fire("SubagentStart", child="replacement")
        self.wave.batch((key, "replacement"))
        self.assertEqual(self.missing(), {key})
        self.fire("SubagentStop", child="replacement")
        self.assertFalse(self.missing())

    def test_shrink_cannot_turn_a_message_into_an_inflight_grant(self):
        self.begin_wave()
        self.cmd("capacity", 2, "--evidence", "only two explicit permits")
        self.reject((self.m, self.message))
        self.reject((self.m, self.message), flags=("--via-message",), reason="Over capacity")
        self.wave.batch((self.f, self.explicit), flags=("--via-followup",))
        self.wave.batch((self.n, "new"))
        self.assertEqual(self.wave.view()[self.m]["status"], "pending")
        self.assertFalse(self.missing())

    def test_message_cannot_take_a_grant_without_an_empty_reservation(self):
        a, b = self.wave.reserve(2)
        self.wave.grant("followup_task")
        self.wave.grant()
        self.fire("SubagentStart", child="new")
        self.reject((a, self.message), flags=("--via-message",))
        self.wave.batch((a, self.explicit), (b, "new"))
        self.assertEqual(self.missing(), {a, b})

    def test_message_cannot_move_an_old_permit_to_a_later_reservation(self):
        (first,) = self.wave.reserve(1)
        seq = self.wave.grant("followup_task")
        (last,) = self.wave.reserve(1)
        self.fire("PreToolUse", tool_name="collaboration.send_message")
        self.reject((first, self.message), flags=("--via-message",))
        self.reject((last, self.explicit), flags=("--via-followup",))
        self.wave.batch((last, self.message), flags=("--via-message",))
        self.wave.batch((first, self.explicit))
        self.assertEqual(self.wave.view()[first]["dispatch_seq"], seq)
        self.assertEqual(self.missing(), {first, last})

    def test_message_requires_empty_directory_and_followup_requires_a_permit(self):
        first, last = self.wave.reserve(2)
        self.reject((first, self.explicit), flags=("--via-followup",))
        self.wave.grant("followup_task")
        self.fire("PreToolUse", tool_name="collaboration.send_message")
        note = self.wave.flow.home / self.wave.view()[first]["directory"] / "existing.txt"
        note.write_bytes(b"unknown work")
        self.reject((first, self.message), flags=("--via-message",), reason="directory")
        self.wave.batch((first, self.explicit), flags=("--via-followup",))
        self.wave.batch((last, self.message), flags=("--via-message",))
        self.assertEqual(note.read_bytes(), b"unknown work")
        self.assertEqual(self.missing(), {first, last})

    def test_flags_require_one_reused_worker_with_an_explicit_identity(self):
        self.begin_wave()
        for via in ("--via-message", "--via-followup"):
            self.reject((self.n, "new"), flags=(via,))
            self.reject((self.m, self.message), (self.n, "new"), (self.f, self.explicit), flags=(via,))
            with self.assertRaises(common.SwarmError):
                self.cmd("start", self.f, "/root/" + self.explicit, via)
            with self.assertRaises(common.SwarmError):
                self.cmd("start", self.f, "main", via, "--local")
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
            self.wave.batch((self.m, self.message), flags=("--via-message", "--via-followup"))
        self.wave.batch((self.m, self.message), flags=("--via-message",))
        self.wave.batch((self.n, "new"), (self.f, self.explicit))
        self.verify_wave()

    def test_ambiguous_unmarked_followup_can_be_retried_explicitly(self):
        self.begin_wave()
        self.wave.batch((self.n, "new"))
        self.reject((self.f, self.explicit), reason="--via-followup")
        self.wave.batch((self.f, self.explicit), flags=("--via-followup",))
        self.wave.batch((self.m, self.message), flags=("--via-message",))
        self.verify_wave()


if __name__ == "__main__":
    unittest.main()
