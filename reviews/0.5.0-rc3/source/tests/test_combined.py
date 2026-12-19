"""Round-two batch and legacy receipt interactions in temporary projects."""

from functools import partial
from pathlib import Path
import unittest
from unittest.mock import patch

import test_batch
import test_legacy
from swarm_it import common, model, records, runtime, store


class CombinedHandoff(unittest.TestCase):
    def setUp(self):
        self.wave = test_batch.BatchRegistration()
        self.addCleanup(self.wave.doCleanups)
        self.wave.setUp()
        self.flow = self.wave.flow
        self.cmd = self.wave.cmd
        self.fire = self.wave.fire
        (aborted,) = self.wave.reserve(1)
        self.wave.grant()
        self.cmd("stop", aborted, "--reason", "host confirmed interruption before registration")
        # The original callback arrived after the last reservation closed.
        self.fire("SubagentStart", child="retired")
        self.token = self.cmd("identify", as_child="retired")["subject"]
        self.assertFalse(any(r.get("launch_seen") for r in self.wave.view().values()))

    def resume(self):
        self.flow.credentials()
        result = self.cmd("preflight")
        self.assertTrue(result["ok"])
        self.assertIn("SubagentStart", result["not_observed"])
        self.cmd("resume", "--evidence", "checked interrupted work and new receipts")
        self.check_redaction()

    def check_redaction(self):
        view = runtime.snapshot(self.wave.db, "alpha", online=True)
        self.assertNotIn(self.token, common.dumps(view))

    def test_replay_without_stop_cannot_claim_a_spawn_after_rebinding(self):
        self.cmd("unbind")
        self.cmd("bind", "--evidence", "returning to the same task")
        self.assertFalse(self.cmd("receipts"))
        self.resume()
        (key,) = self.wave.reserve(1)
        self.wave.grant()
        self.fire("SubagentStart", child="retired")
        before = self.wave.db.read("alpha")
        with self.assertRaises(common.SwarmError):
            self.wave.batch((key, "retired"))
        self.wave.assert_unchanged(before)
        self.fire("SubagentStart", child="fresh")
        self.wave.batch((key, "fresh"))
        self.assertEqual(self.wave.view()[key]["agent"], "/root/fresh")
        self.check_redaction()

    def test_interrupted_stop_projection_and_takeover_do_not_rearm_an_old_launch(self):
        with patch.object(store.Store, "_flush", side_effect=OSError("interrupted after commit")):
            self.assertIn("systemMessage", self.fire("SubagentStop", child="retired"))
        stops = [r for r in self.cmd("receipts") if r["event"] == "SubagentStop"]
        self.assertEqual(len(stops), 1)
        note = self.flow.home / "findings.md"
        note.write_bytes(b"review this note")
        self.flow.actor = "incoming"
        result = self.cmd("bind", "--takeover", "--preserve", "--evidence", "prior controller offline")
        self.assertEqual((Path(result["backup"]) / note.name).read_bytes(), b"review this note")
        self.assertEqual(self.cmd("receipts"), stops)
        self.resume()
        first, second = self.wave.reserve(2)
        self.wave.grant()
        self.wave.grant()
        self.fire("SubagentStart", child="retired")
        self.fire("SubagentStart", child="fresh")
        before = self.wave.db.read("alpha")
        with self.assertRaises(common.SwarmError):
            self.wave.batch((first, "retired"), (second, "fresh"))
        self.wave.assert_unchanged(before)
        self.fire("SubagentStart", child="another")
        self.wave.batch((first, "another"), (second, "fresh"))
        self.assertEqual(self.wave.view()[first]["agent"], "/root/another")
        self.assertEqual([r for r in self.cmd("receipts") if r["event"] == "SubagentStop"], stops)
        self.check_redaction()


class CompletedHandoff(unittest.TestCase):
    def test_restart_before_followup_registration_keeps_the_completed_turn_intact(self):
        old = test_legacy.LegacyReceiptTests()
        self.addCleanup(old.doCleanups)
        old.setUp()
        # Simulate the first release's bare-CR projection without running archived code.
        with patch.object(store, "project", partial(records.project, legacy_cr=True)):
            old.cmd("finding", "check", "left\rright")
        entry = old.cmd("verify")
        note = old.flow.home / "findings.md"
        self.assertIn(b"leftright", note.read_bytes())
        with patch.object(store.Store, "_flush", side_effect=OSError("interrupted after commit")):
            self.assertIn("systemMessage", old.fire("SubagentStop", child=old.worker))
        old.flow.actor = "incoming"
        old.cmd("bind", "--takeover", "--preserve", "--evidence", "prior controller offline")
        (stop,) = old.cmd("receipts")
        self.assertEqual(stop["record_hash"], common.digest(common.dumps(entry["verified"])))
        self.assertIn(b"left / right", note.read_bytes())
        old.flow.credentials()
        old.cmd("resume", "--evidence", "rechecked closed work")
        (order,) = old.cmd("reserve", "--slots", 1)["dispatch"]
        grant = old.grant()
        old.fire("SubagentStart", child=old.worker)
        old.fire("SubagentStop", child=old.worker)
        old.cmd("start", order["key"], "/root/" + old.worker, "--subject", old.subject)
        state = old.db.read("alpha")
        self.assertEqual(model.lookup(state, old.worker), old.original)
        self.assertEqual(state["late_stops"][old.worker], old.stop["seq"])
        self.assertGreaterEqual(model.lookup(state, order["key"])["host_stop_seq"], grant)
        self.assertFalse(list(runtime.missing_stops(state, old.db.receipts("alpha"))))
        self.assertNotIn(old.subject, common.dumps(runtime.public_state(state)))
