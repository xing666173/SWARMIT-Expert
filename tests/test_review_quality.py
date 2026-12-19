"""Review checks for ordinary handoff, retry and delivery workflows.

The helper host is synthetic. File I/O, SQLite and the local viewer are real.
"""

import hashlib
import http.client
import json
import unittest
from urllib.parse import urlsplit

import bootstrap  # noqa: F401
import test_quality
import test_runtime
from swarm_it import model, quality, records, runtime
from swarm_it.common import SwarmError
from swarm_it.store import principal


class HandoffReview(unittest.TestCase):
    def setUp(self):
        self.flow = test_runtime.Workflow()
        self.addCleanup(self.flow.doCleanups)
        self.flow.setUp()
        self.flow.ready()
        self.cmd = self.flow.run_cmd

    def test_existing_work_is_preserved_while_other_routes_can_start(self):
        directory = self.flow.home / "work" / "P01-A-1"
        directory.mkdir(parents=True, exist_ok=True)
        note = directory / "saved-note.txt"
        note.write_text("saved", encoding="utf8")
        watch = self.cmd("watch")
        self.assertEqual(set(watch["ready"]), {"P02-A-1", "P01-B-1"})
        response = self.cmd("reserve", "--slots", 3)
        self.assertEqual({x["key"] for x in response["dispatch"]}, set(watch["ready"]))
        self.assertIn("P01-A-1", response["blocked"])
        self.assertEqual(note.read_text("utf8"), "saved")
        self.assertEqual(len(self.cmd("verify")["verified"]), 4)

    def test_dashboard_shows_assignment_without_thread_receipts(self):
        (brief,) = self.flow.dispatch()
        key = brief["key"]
        self.flow.fire("SubagentStop", child=key)
        url = urlsplit(self.flow.server.url)
        client = http.client.HTTPConnection("127.0.0.1", url.port, timeout=5)
        self.addCleanup(client.close)
        client.request("GET", url.path + "state")
        reply = client.getresponse()
        self.assertEqual(reply.status, 200)
        snapshot = json.loads(reply.read())
        self.assertEqual(snapshot["gates"]["hooks"], "verified")
        self.assertEqual(snapshot["seq"], self.cmd("verify")["seq"])
        entry = next(row for row in snapshot["rows"] if row["key"] == key)
        self.assertEqual(entry["agent"], "/root/" + key)
        self.assertIn("SubagentStop", {e["kind"] for e in snapshot["events"]})
        self.assertNotIn(principal(key)[:16], json.dumps(snapshot, ensure_ascii=False))
        for name in ("permitted", "dispatch_kind", "dispatch_seq", "subject", "launch_seen"):
            self.assertNotIn(name, entry)
        actual = self.flow.store.read("alpha")
        self.assertEqual(model.lookup(actual, key)["subject"], principal(key))
        self.assertTrue(model.lookup(actual, key)["permitted"])

    def test_takeover_with_preserve_reports_saved_notes(self):
        note = self.flow.home / "findings.md"
        note.write_bytes(b"handover only")
        self.flow.actor = "second-session"
        result = self.cmd("bind", "--takeover", "--preserve", "--evidence", "closed prior session")
        self.assertEqual(result["phase"], "paused")
        self.assertTrue(result.get("backup"))
        self.assertEqual((self.flow.home / result["backup"] / note.name).read_bytes(), b"handover only")
        self.assertNotIn("backup", self.cmd("verify"))

    def test_old_plan_is_not_advertised_to_a_new_controller(self):
        diagram = self.flow.home / "plan.html"
        old = diagram.read_bytes()
        plan = json.loads(self.flow.plan.read_bytes())
        plan["version"] = "updated"
        path = self.flow.project / "revision.json"
        path.write_text(json.dumps(plan), encoding="utf-8")
        draft = self.cmd("revise", path, "--reason", "updated plan")
        new = diagram.read_bytes()
        self.assertNotEqual(old, new)
        diagram.write_bytes(old)
        self.flow.actor = "second-session"
        result = self.cmd("bind", "--takeover", "--evidence", "closed prior session")
        self.assertEqual(result["fingerprint"], draft["fingerprint"])
        self.assertIsNone(result["diagram"])
        self.assertIn("plan.html", result["diagram_issue"])
        self.assertEqual(self.cmd("verify")["diagram_issue"], result["diagram_issue"])
        self.assertTrue(any("plan.html" in c["action"] for c in self.cmd("watch")["checks"]))
        self.assertEqual(diagram.read_bytes(), old)
        self.cmd("resume", "--evidence", "confirmed draft state")
        with self.assertRaisesRegex(SwarmError, "confirmation diagram"):
            self.cmd("confirm", draft["fingerprint"], "--evidence", "decline stale diagram")
        self.cmd("recover", "--preserve")
        self.assertEqual(diagram.read_bytes(), new)
        self.assertNotIn("diagram_issue", self.cmd("verify"))
        confirmed = self.cmd("confirm", draft["fingerprint"], "--evidence", "reviewed updated plan")
        self.assertTrue(confirmed["diagram"])


class DeliveryReview(unittest.TestCase):
    def setUp(self):
        self.flow = test_quality.QualityTests()
        self.addCleanup(self.flow.doCleanups)
        self.flow.setUp()
        self.s, self.home = self.flow.s, self.flow.home

    def make_custom(self):
        release = self.flow.integrated()
        out = self.home / release["directory"] / "_final" / "summary.txt"
        out.parent.mkdir()
        out.write_bytes(b"edited summary")
        quality.assembled(self.s, self.home, ["_final/summary.txt"], "custom report")
        return out

    def accept_all(self):
        for req in self.s["plan"]["requirements"]:
            quality.accept(self.s, self.home, req["id"], "checked in fixture")

    def test_watch_reports_changed_integration_copy_before_delivery(self):
        integration = self.flow.integrated()
        folder = self.home / integration["directory"]
        self.assertEqual(runtime.advise(self.s, self.home)["checks"], [])
        (folder / "P01/result.txt").write_bytes(b"new revision")
        with self.assertRaises(SwarmError):
            quality.accept(self.s, self.home, "R1", "changed")
        self.assertTrue(runtime.advise(self.s, self.home)["checks"])

    def test_watch_flags_post_delivery_change_without_reopening_run(self):
        output = self.make_custom()
        self.accept_all()
        quality.deliver(self.s, self.home, "verified")
        self.assertEqual(runtime.advise(self.s, self.home)["checks"], [])
        output.write_bytes(b"second version")
        self.assertTrue(runtime.advise(self.s, self.home)["checks"])
        self.assertEqual(self.s["phase"], "delivered")
        with self.assertRaises(SwarmError):
            quality.accept(self.s, self.home, "R1", "already delivered")

    def test_assembled_manifest_remains_in_progress_after_rework(self):
        output = self.make_custom()
        digest = hashlib.sha256(output.read_bytes()).hexdigest()
        release = self.s["integration"]["directory"]
        quality.rework(self.s, "P01", "redo source")
        progress = records.project(self.s)["progress.md"]
        self.assertIn(digest, progress)
        self.assertIn(release + "/_final/summary.txt", progress.replace("\\_", "_"))

    def test_retry_of_reworked_merge_retains_reference_only_provenance(self):
        self.flow.integrated(merge=True)
        quality.rework(self.s, "P01", "check sources")
        (row,) = model.reserve(self.s, 3)
        self.assertEqual(row["previous_sources"], ["P01-A-1", "P01-B-1"])
        self.flow.finish(row, passed=False)
        new = quality.retry(self.s, row["key"], "second review")
        self.assertEqual(new["sources"], [])
        self.assertEqual(new.get("previous_sources"), ["P01-A-1", "P01-B-1"])
        self.assertEqual(new["replaces"], row["key"])

    def test_reserved_final_folder_needs_full_file_inventory(self):
        output = self.make_custom()
        self.accept_all()
        annex = output.parent / "appendix" / "notes.txt"
        annex.parent.mkdir()
        annex.write_text("review new annex", encoding="utf8")
        with self.assertRaises(SwarmError):
            quality.deliver(self.s, self.home, "forgot appendix")
        with self.assertRaises(SwarmError):
            quality.assembled(self.s, self.home, ["_final/summary.txt"], "incomplete set")
        self.assertEqual(annex.read_text("utf8"), "review new annex")
        quality.assembled(
            self.s, self.home, ["_final/summary.txt", "_final/appendix/notes.txt"], "complete"
        )
        self.assertEqual(self.s["acceptance"], {})
        self.accept_all()
        quality.deliver(self.s, self.home, "verified all outputs")
        self.assertEqual(self.s["phase"], "delivered")
