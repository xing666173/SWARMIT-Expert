"""Batched review and selection, no extra communication required."""

import json
from pathlib import Path
import unittest

import bootstrap  # noqa: F401
import test_runtime
from test_rc3_floor import plan
from swarm_it.common import SwarmError


class Batch(unittest.TestCase):
    def setUp(self):
        self.flow = test_runtime.Workflow()
        self.flow.setUp()
        self.addCleanup(self.flow.doCleanups)
        self.flow.floor_fixture.stop()
        self.call = self.flow.run_cmd
        path = self.flow.project / "batch.json"
        path.write_text(json.dumps(dict(plan(), version="batch")), encoding="utf8")
        self.flow.init = self.call("revise", path, "--reason", "batch fixture")
        self.flow.ready()
        self.orders = self.flow.dispatch(2)
        for order in self.orders:
            self.assertEqual(order["fork_turns"], "none")
            k = order["key"]
            (Path(order["directory"]) / "file").write_bytes(k.encode())
            self.call(
                "report",
                k,
                "--current",
                "done",
                "--next",
                "submit",
                "--done",
                len(order["checks"]),
                as_child=k,
            )
            self.call("submit", k, "--file", "file", "--evidence", "verified", as_child=k)
            self.flow.fire("SubagentStop", child=k)
        self.x, self.y = [o["key"] for o in self.orders]

    def test_no_peer_message_required_and_atomic_rollback(self):
        x, y = self.x, self.y
        for cmd1, cmd2 in [
            (["review", x, "pass", "--evidence", "checked"], "verified"),
            (["select", x, "--reason", "compared"], "approved"),
        ]:
            prior = self.call("status")["seq"]
            with self.assertRaises(SwarmError):
                self.call(*cmd1, "--also", x, cmd2)
            self.assertEqual(self.call("status")["seq"], prior)
            self.call(*cmd1, "--also", y, cmd2)
            self.assertEqual(self.call("status")["seq"], prior + 1)
        status = self.call("status")
        self.assertEqual(status["selected"], {"P01": x, "P02": y})
        self.assertEqual(status["coordination"]["counts"]["peer"], 0)
        self.assertEqual(
            [r["review"] for r in status["rows"] if r["status"] == "selected"], ["checked", "verified"]
        )

    def test_invalid_review_or_changed_file_rejects_whole_batch(self):
        def act(verdict):
            self.call("review", self.x, verdict, "--evidence", "verified", "--also", self.y, "checked")

        prior = self.call("status")["seq"]
        with self.assertRaisesRegex(SwarmError, "requires every entry to pass"):
            act("fail")
        (Path(self.orders[1]["directory"]) / "file").write_bytes(b"changed")
        with self.assertRaisesRegex(SwarmError, "changed"):
            act("pass")
        self.assertEqual(self.call("status")["seq"], prior)
