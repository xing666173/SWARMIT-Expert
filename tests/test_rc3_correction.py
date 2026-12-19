"""Correction coverage. Real file checks, isolated state and synthetic controller events."""

import copy
from pathlib import Path
import tempfile
import unittest

import test_model
import test_runtime
from swarm_it import model, quality
from swarm_it.common import SwarmError


class CorrectedWork(unittest.TestCase):
    key = "P01-A-1"

    def setUp(self):
        self.state = test_model.started()
        self.row = model.lookup(self.state, self.key)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.folder = self.home / self.row["directory"]
        self.folder.mkdir(parents=True)
        self.old = self.file("draft")
        model.report(self.state, self.key, "draft", "check", 2, evidence="old evidence", artifacts=self.old)
        model.correct(self.state, self.key, "R1 fix units")
        self.c = self.row["corrections"][0]

    def file(self, text, name="value.txt"):
        (self.folder / name).write_text(text, encoding="utf-8")
        return quality.files(self.folder, [name])

    def ack(self, **kwargs):
        model.report(self.state, self.key, "working", "retest", ack_id="C1", ack="received", **kwargs)

    def submit(self):
        self.ack()
        model.submit(self.state, self.key, self.file("fixed"), "new evidence")

    def test_duplicate_and_stopped_worker(self):
        with self.assertRaises(SwarmError):
            model.correct(self.state, self.key, "R1   fix units")
        self.row["host_stopped"] = "recorded"
        with self.assertRaises(SwarmError):
            model.correct(self.state, self.key, "R2 fix")
        with self.assertRaises(SwarmError):
            self.ack()
        self.assertEqual(len(self.row["corrections"]), 1)
        self.assertFalse(self.c["ack"])

    def test_invalid_source_can_hold_but_cannot_ack(self):
        self.row["invalid_source"] = "retired"
        model.pause(self.state, "stale merge input")
        before = copy.deepcopy(self.state)
        with self.assertRaisesRegex(SwarmError, "Merge source invalid"):
            self.ack(hold=True)
        self.assertEqual(before, self.state)
        model.report(self.state, self.key, "paused", "stop", hold=True)
        self.assertEqual(self.row["status"], "paused")
        self.assertFalse(self.c["ack"])

    def test_instruction_text_is_not_a_review(self):
        self.submit()
        with self.assertRaisesRegex(SwarmError, "review"):
            model.review(self.state, self.key, True, "R1    fix units")
        self.assertFalse(self.c["retest"])
        self.assertEqual(self.row["status"], "submitted")
        model.review(self.state, self.key, True, "confirmed units from output")
        self.assertTrue(self.c["passed"])

    def test_receipt_is_not_repair_and_renaming_is_not_change(self):
        self.ack(artifacts=self.file("before ack"), evidence="claimed fixed")
        before = copy.deepcopy(self.state)
        for text in ("received", "claimed fixed", "old    evidence", "R1 fix units"):
            with self.subTest(text=text), self.assertRaises(SwarmError):
                model.submit(self.state, self.key, self.file("changed"), text)
        for data in ("draft", "before ack"):
            with self.subTest(data=data), self.assertRaises(SwarmError):
                model.submit(self.state, self.key, self.file(data, "renamed"), "new evidence")
        self.assertEqual(before, self.state)
        proof = self.file("tested", "results.txt")
        model.submit(self.state, self.key, self.file("draft") + proof, "rechecked original")
        self.assertEqual(self.c["before"], self.old)
        self.assertEqual(self.c["artifacts"], self.old + proof)

    def test_independent_retest_bound_to_key_version_manifest(self):
        self.submit()
        with self.assertRaises(SwarmError):
            model.review(self.state, self.key, True, "new evidence")
        for field, value in (("version", "V2"), ("key", "P01-A-2"), ("artifacts", self.old)):
            previous = self.c[field]
            self.c[field] = value
            with self.subTest(field=field), self.assertRaises(SwarmError):
                model.review(self.state, self.key, True, "independent review")
            self.c[field] = previous
        self.assertFalse(self.c["retest"])
        model.review(self.state, self.key, True, "independent review")
        self.assertTrue(self.c["passed"])
        quality.verify_row(self.home, self.row)
        self.c["artifacts"][0]["size"] = 99
        with self.assertRaises(SwarmError):
            quality.verify_row(self.home, self.row)
        model.review(self.state, self.key, False, "wrong result")
        self.assertFalse(self.c["passed"])
        self.assertEqual(self.c["retest"], "wrong result")

    def test_missing_legacy_snapshot_can_fail_without_reopening_the_old_worker(self):
        self.submit()
        for field in ("version", "artifacts", "submitted_at"):
            self.c.pop(field)
        with self.assertRaises(SwarmError):
            model.review(self.state, self.key, True, "undocumented")
        model.review(self.state, self.key, False, "re-check with provenance")
        other = quality.retry(self.state, self.key, "corrected worker")
        self.assertNotEqual(other["key"], self.key)
        self.assertFalse(other["corrections"])

    def test_submitted_manifest_drift_cannot_release_dependent(self):
        flow = test_runtime.Workflow()
        flow.setUp()
        self.addCleanup(flow.doCleanups)
        flow.ready()
        job, side, other = flow.dispatch(3)
        cmd = flow.run_cmd
        key = job["key"]
        cmd("correct", key, "--instruction", "R1 check precision")
        cmd(
            "report",
            key,
            "--current",
            "checking",
            "--next",
            "verify",
            "--done",
            len(job["checks"]),
            "--ack-id",
            "C1",
            "--ack",
            "understood",
            as_child=key,
        )
        file = Path(job["directory"]) / "summary.json"
        file.write_bytes(b"[]")
        cmd("submit", key, "--file", file.name, "--evidence", "worker proof", as_child=key)
        flow.fire("SubagentStop", child=key)
        for item in (side, other):
            flow.finish(item)
        cmd("select", side["key"], "--reason", "independent reference")
        file.write_bytes(b"changed")
        with self.assertRaises(SwarmError):
            cmd("review", key, "pass", "--evidence", "invalid review")
        self.assertFalse(cmd("watch")["ready"])
        file.write_bytes(b"[]")
        cmd("review", key, "pass", "--evidence", "verified SHA and format")
        cmd("select", key, "--reason", "passed")
        self.assertEqual(cmd("watch")["ready"], ["P03-A-1"])
