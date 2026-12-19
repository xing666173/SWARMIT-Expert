"""Synthetic callbacks on temporary ledgers with invalidated merge reservations."""

import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

import test_batch
from swarm_it import board, common


class ReconcileTests(unittest.TestCase):
    def setUp(self):
        url = "http://127.0.0.1:12345/" + "x" * 32 + "/"
        self.enterContext(patch.object(board, "make_server", return_value=Mock(url=url)))
        self.enterContext(patch.object(board, "live_url", return_value=url))
        self.enterContext(patch.object(board, "_marker", return_value=url))
        self.wave = test_batch.BatchRegistration()
        self.addCleanup(self.wave.doCleanups)
        self.wave.setUp()
        self.cmd = self.wave.cmd
        self.fire = self.wave.fire

    def reject(self, *entries, flags=(), reason=""):
        before = self.wave.db.read("alpha")
        receipts = self.cmd("receipts")
        with self.assertRaisesRegex(common.SwarmError, reason):
            self.wave.batch(*entries, flags=flags)
        self.wave.assert_unchanged(before)
        self.assertEqual(receipts, self.cmd("receipts"))

    def merge(self, left, right):
        args = ("--variant", "C", "--tool", "editor", "--reason", "combine checked drafts")
        return self.cmd("merge", left, right, *args)["key"]

    def test_pause_requires_verified_stops_instead_of_registering_an_invalidated_wave(self):
        flow = self.wave.flow
        for order in flow.dispatch(3):
            flow.finish(order)
        editor = self.merge("P01-A-1", "P01-B-1")
        self.assertEqual(self.wave.reserve(1), [editor])
        self.cmd("review", "P02-A-1", "fail", "--evidence", "refresh independent branch")
        self.cmd("retry", "P02-A-1", "--reason", "new inputs")
        (other,) = self.wave.reserve(1)
        self.wave.grant()
        self.wave.grant()
        for worker in (other, editor):
            self.fire("SubagentStart", child=worker)
        self.cmd("review", "P01-A-1", "fail", "--evidence", "source no longer valid")

        def advice(key):
            return next(p["action"] for p in self.cmd("watch")["checks"] if p.get("key") == key)

        self.assertIn("register the other valid threads", advice(editor))
        self.fire("Interrupt")
        self.assertEqual(self.cmd("status")["phase"], "paused")
        self.assertNotIn("register the other valid threads", advice(editor))
        for key in (editor, other):
            self.assertIn("stop", advice(key))
            self.assertIn("before resuming", advice(key))
        self.assertNotIn("redispatch", self.wave.view()[editor]["next"])
        flow.credentials()
        self.reject((other, other), reason="Dispatch is paused")
        for key in (other, editor):
            with self.assertRaisesRegex(common.SwarmError, "verify that work has stopped"):
                self.cmd("resume", "--evidence", "still waiting")
            self.fire("SubagentStop", child=key)
            self.cmd("stop", key, "--reason", "verified interrupted worker")
        self.cmd("resume", "--evidence", "all stops verified")
        self.assertEqual(self.wave.view()[editor]["status"], "superseded")
        self.assertEqual(self.cmd("retry", other, "--reason", "new worker")["key"], "P02-A-3")
        self.assertIn("P02-A-3", self.cmd("watch")["ready"])

    def test_watch_keeps_stop_immediate_but_defers_retry_for_late_files_during_pause(self):
        (order,) = self.cmd("reserve", "--slots", 1)["dispatch"]
        key = order["key"]
        self.cmd("pause", "--reason", "verify unconfirmed launch")
        (Path(order["directory"]) / "late.txt").write_bytes(b"late checkpoint")

        def advice():
            return next(p["action"] for p in self.cmd("watch")["checks"] if p.get("key") == key)

        self.assertRegex(advice(), "stop.*After resuming.*retry")
        self.cmd("stop", key, "--reason", "verified interrupted worker")
        self.assertRegex(advice(), "Inspect.*reassign.*after resuming")
        with self.assertRaisesRegex(common.SwarmError, "Resume"):
            self.cmd("retry", key, "--reason", "too soon")
        self.cmd("resume", "--evidence", "verified late checkpoint")
        self.assertNotIn("after resuming", advice())
        new = self.cmd("retry", key, "--reason", "new worker")["key"]
        self.assertIn(new, self.cmd("watch")["ready"])

    def test_paused_watch_defers_decisions_but_keeps_evidence_checks_available(self):
        flow = self.wave.flow
        for order in flow.dispatch(3):
            if order["key"] != "P02-A-1":
                flow.finish(order)
                continue
            key = order["key"]
            output = Path(order["directory"]) / "draft.txt"
            output.write_bytes(b"draft")
            self.cmd(
                "report",
                key,
                "--done",
                len(order["checks"]),
                "--current",
                "done",
                "--next",
                "review",
                "--file",
                output.name,
                as_child=key,
            )
            self.cmd("submit", key, "--file", output.name, "--evidence", "ready", as_child=key)
            self.fire("SubagentStop", child=key)
        self.cmd("review", "P01-A-1", "fail", "--evidence", "needs correction")
        previous = self.cmd("watch")["checks"]
        self.cmd("pause", "--reason", "verify before continuing")
        actions = {p.get("key", p.get("task")): p["action"] for p in self.cmd("watch")["checks"]}
        self.assertRegex(actions["P01-A-1"], "Inspect.*select a candidate.*after resuming")
        self.assertRegex(actions["P01"], "Select.*after resuming")
        self.assertRegex(actions[key], "Review.*after resuming")
        self.cmd("audit", key, "--evidence", "verified draft during pause")
        output.write_bytes(b"later change")
        self.assertRegex(str(self.cmd("watch")["checks"]), "Verify manually.*fix.*after resuming")
        output.write_bytes(b"draft")
        self.cmd("resume", "--evidence", "verified")
        self.assertEqual(self.cmd("watch")["checks"], previous)
        self.cmd("review", key, "pass", "--evidence", "verified")
        self.cmd("select", "P01-B-1", "--reason", "verified fallback")

    def test_one_idle_worker_can_use_a_visible_permit_without_a_flag(self):
        (job,) = self.wave.flow.dispatch()
        self.wave.flow.finish(job)
        active, blank = self.wave.reserve(2)
        seq = self.wave.grant("followup_task")
        self.wave.batch((active, job["key"]))
        rows = self.wave.view()
        self.assertEqual(rows[active]["dispatch_seq"], seq)
        self.assertNotIn("permitted", rows[blank])

    def test_one_idle_worker_cannot_use_a_hidden_permit_to_bypass_shrink(self):
        (first,) = self.wave.flow.dispatch()
        self.wave.flow.finish(first)
        worker = first["key"]
        spare, second = self.cmd("reserve", "--slots", 2)["dispatch"]
        self.cmd("stop", spare["key"], "--reason", "verified unused")
        self.wave.grant("followup_task")
        key = second["key"]
        self.wave.batch((key, worker), flags=("--via-followup",))
        (Path(second["directory"]) / "draft.txt").write_bytes(b"second draft")
        self.cmd(
            "report",
            key,
            "--done",
            len(second["checks"]),
            "--current",
            "done",
            "--next",
            "review",
            "--file",
            "draft.txt",
            as_child=worker,
        )
        self.cmd("audit", key, "--evidence", "checked draft")
        self.cmd("submit", key, "--file", "draft.txt", "--evidence", "proof", as_child=worker)
        self.fire("SubagentStop", child=worker)
        self.cmd("review", key, "pass", "--evidence", "examined")
        editor = self.merge(worker, key)
        self.assertEqual(self.wave.reserve(1), [editor])
        self.cmd("retry", spare["key"], "--reason", "independent branch")
        (target,) = self.wave.reserve(1)
        seq = self.wave.grant("followup_task")
        self.cmd("review", worker, "fail", "--evidence", "source no longer valid")
        self.fire("PreToolUse", tool_name="collaboration.send_message")
        self.cmd("capacity", 1, "--evidence", "only explicit permits are in flight")
        self.reject((target, worker), reason="--via-followup")
        self.reject((target, worker), flags=("--via-message",), reason="Over capacity")
        self.wave.batch((target, worker), flags=("--via-followup",))
        rows = self.wave.view()
        self.assertEqual(rows[target]["dispatch_seq"], seq)
        self.assertNotIn("permitted", rows[editor])
        self.assertEqual(rows[editor]["status"], "reserved")

    def test_first_recovery_cannot_hide_a_blank_from_a_second_recovery(self):
        flow = self.wave.flow
        plan = json.loads(flow.plan.read_text("utf8"))
        plan["version"] = "double"
        for task in plan["tasks"][1:]:
            task["depends"] = []
            task["variants"].append(dict(task["variants"][0], id="B"))
        path = flow.project / "extra.json"
        path.write_text(json.dumps(plan), encoding="utf8")
        self.cmd("capacity", 6, "--evidence", "fixture")
        draft = self.cmd("revise", path, "--reason", "verify independent branches")
        self.cmd("confirm", draft["fingerprint"], "--evidence", "fixture")
        for order in flow.dispatch(6):
            flow.finish(order)
        first = self.merge("P01-A-2", "P01-B-2")
        second = self.merge("P02-A-2", "P02-B-1")
        self.assertEqual(self.wave.reserve(2), [first, second])
        for old in ("P03-A-2", "P03-B-1"):
            self.cmd("review", old, "fail", "--evidence", "recheck")
            self.cmd("retry", old, "--reason", "refresh")
        independent, blank = self.wave.reserve(2)
        early = self.wave.grant()
        self.fire("SubagentStart", child="fresh")
        held = self.wave.grant("followup_task")
        self.cmd("review", "P01-A-2", "fail", "--evidence", "first editor lost a source")
        middle = self.wave.grant()
        self.fire("SubagentStart", child="other")
        self.cmd("review", "P02-A-2", "fail", "--evidence", "second editor lost a source")
        self.fire("PreToolUse", tool_name="collaboration.send_message")
        self.assertNotIn("permitted", self.wave.view()[blank])
        self.reject((independent, "fresh"), (blank, "P03-B-1"))
        self.wave.batch((blank, "P03-B-1"), flags=("--via-message",))

        # With a new, explicitly permitted branch the complete batch is legal.
        self.cmd("retry", "P01-A-2", "--reason", "replace failed source")
        (extra,) = self.wave.reserve(1)
        last = self.wave.grant()
        self.fire("SubagentStart", child="latest")
        self.wave.batch((independent, "fresh"), (extra, "latest"))
        rows = self.wave.view()
        self.assertNotIn("permitted", rows[blank])
        self.assertEqual(
            [rows[key]["dispatch_seq"] for key in (independent, first, second, extra)],
            [early, held, middle, last],
        )
        for key in (first, second):
            self.assertLess(rows[key]["dispatch_seq"], rows[key]["invalidated_seq"])
            self.assertEqual(rows[key]["status"], "reserved")
