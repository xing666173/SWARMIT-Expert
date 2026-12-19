"""Exercise quality gates against real files in disposable run directories."""

import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

import bootstrap
from swarm_it import model, quality
from swarm_it.common import SwarmError
from swarm_it.records import plan_hash


class QualityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        path = bootstrap.SCRIPTS.parent / "assets" / "plan.example.json"
        self.plan = json.loads(path.read_text(encoding="utf-8"))
        self.init_state()

    def init_state(self):
        self.s = model.initial("fixture", self.plan, 3)
        model.confirm(self.s, plan_hash(self.plan), "test fixture")

    def artifact(self, key):
        return self.home / model.lookup(self.s, key)["directory"] / "result.txt"

    def finish(self, row, passed=True):
        key = row["key"]
        model.start(self.s, key, f"agent-{key}")
        file = self.artifact(key)
        file.parent.mkdir(parents=True)
        file.write_bytes(key.encode("ascii"))
        artifacts = quality.files(file.parent, [file.name])
        self.assertEqual(artifacts[0]["sha256"], hashlib.sha256(file.read_bytes()).hexdigest())
        model.report(self.s, key, "complete", "submit", done=row["total"])
        model.submit(self.s, key, artifacts, "file ready")
        model.review(self.s, key, passed, "initial review " + key)
        return row

    def finish_ready(self):
        return [self.finish(row) for row in model.reserve(self.s, 3)]

    def select(self, key):
        quality.select(self.s, self.home, key, "same acceptance criteria")

    def combine(self):
        return quality.merge(self.s, self.home, ["P01-A-1", "P01-B-1"], "C", "Python", "complementary")

    def upstream(self, merge=False):
        self.finish_ready()
        if merge:
            self.combine()
            self.finish_ready()
        self.select("P01-C-1" if merge else "P01-A-1")
        self.select("P02-A-1")

    def integrated(self, merge=False):
        self.upstream(merge)
        while rows := self.finish_ready():
            for row in rows:
                self.select(row["key"])
        return quality.integrate(self.s, self.home)

    def test_wait_for_all_reviews_select_one_archive_other(self):
        first, other, alt = model.reserve(self.s, 3)
        self.finish(first)
        self.finish(other)
        with self.assertRaises(SwarmError):
            self.select(first["key"])
        self.finish(alt)
        self.select(first["key"])
        self.assertEqual(alt["status"], "rejected")
        self.assertEqual(self.artifact(alt["key"]).read_bytes(), alt["key"].encode())
        with self.assertRaises(SwarmError):
            self.select(alt["key"])
        with self.assertRaises(SwarmError):
            model.review(self.s, first["key"], False, "must use rework")
        with self.assertRaises(SwarmError):
            quality.integrate(self.s, self.home)

    def test_merge_is_a_distinct_candidate_with_its_own_review(self):
        self.finish_ready()
        for sources in (["P01-A-1", "P02-A-1"], ["P01-A-1", "P01-A-1"]):
            with self.assertRaises(SwarmError):
                quality.merge(self.s, self.home, sources, "C", "tool", "invalid")
        merged = self.combine()
        self.assertEqual(merged["sources"], ["P01-A-1", "P01-B-1"])
        with self.assertRaises(SwarmError):
            self.select("P01-A-1")
        self.finish_ready()
        self.select(merged["key"])
        self.assertEqual(self.s["selected"]["P01"], "P01-C-1")
        self.assertTrue(all(model.lookup(self.s, k)["status"] == "rejected" for k in merged["sources"]))
        self.select("P02-A-1")
        (downstream,) = model.reserve(self.s, 3)
        self.assertEqual(downstream["inputs"]["P01"], "P01-C-1")
        self.artifact("P01-B-1").write_text("modified", encoding="utf-8")
        with self.assertRaises(SwarmError):
            quality.verify_dependencies(self.s, self.home, merged)

    def test_rejected_merged_version_preserves_best_individual(self):
        self.finish_ready()
        merged = self.combine()
        self.finish(model.reserve(self.s, 1)[0], passed=False)
        with self.assertRaises(SwarmError):
            self.select(merged["key"])
        self.select("P01-B-1")
        self.assertEqual(self.s["selected"]["P01"], "P01-B-1")

    def test_hash_drift_before_selection_can_be_reviewed_and_retried(self):
        self.finish_ready()
        key = "P01-B-1"
        file = self.artifact(key)
        file.write_bytes(file.read_bytes().lower())  # Same byte count, changed digest.
        with self.assertRaises(SwarmError):
            self.select("P01-A-1")
        with self.assertRaises(SwarmError):
            self.combine()
        with self.assertRaises(SwarmError):
            model.review(self.s, key, True, "cannot override previous review")
        model.review(self.s, key, False, "hash changed")
        history = [e["message"] for e in self.s["events"] if e["kind"] == "review" and e["key"] == key]
        self.assertEqual(len(history), 2)
        self.assertIn("initial review", history[0])
        self.assertIn("hash changed", history[1])
        retry = quality.retry(self.s, key, "recreate from input")
        self.assertEqual(retry["key"], "P01-B-2")
        self.assertEqual(retry["replaces"], key)
        self.assertFalse(self.artifact(retry["key"]).exists())
        self.finish_ready()
        self.select(retry["key"])
        self.assertTrue(file.is_file())

    def test_partial_rework_preserves_unrelated_and_blocks_busy_downstream(self):
        self.upstream()
        (downstream,) = model.reserve(self.s, 3)
        model.start(self.s, downstream["key"], "downstream")
        before = copy.deepcopy(self.s)
        with self.assertRaises(SwarmError):
            quality.rework(self.s, "P01", "failure")
        self.assertEqual(before, self.s)
        model.stop(self.s, downstream["key"], "stopped after checkpoint")
        quality.rework(self.s, "P01", "failure")
        self.assertEqual(self.s["selected"], {"P02": "P02-A-1"})
        self.assertEqual([r["key"] for r in model.current(self.s, "P01")], ["P01-A-2"])
        self.assertEqual([r["key"] for r in model.available(self.s)[0]], ["P01-A-2"])
        self.finish_ready()
        self.select("P01-A-2")
        (updated,) = model.reserve(self.s, 1)
        self.assertEqual(updated["key"], "P03-A-2")
        self.assertEqual(updated["inputs"], {"P01": "P01-A-2", "P02": "P02-A-1"})

    def test_rework_after_integration_invalidates_transitive_dependents(self):
        task = dict(copy.deepcopy(self.plan["tasks"][-1]), id="P04", depends=["P03"])
        self.plan["tasks"].append(task)
        self.init_state()
        first = self.integrated(merge=True)
        quality.accept(self.s, self.home, "R1", "checked")
        self.assertEqual(quality.affected(self.s, "P01"), {"P01", "P03", "P04"})
        quality.rework(self.s, "P01", "failed overall check")
        self.assertEqual(self.s["phase"], "active")
        self.assertEqual(self.s["acceptance"], {})
        self.assertIsNone(self.s["integration"])
        self.assertTrue((self.home / first["directory"] / "P04/result.txt").exists())
        self.assertEqual(self.s["selected"], {"P02": "P02-A-1"})
        (merged,) = model.current(self.s, "P01")
        self.assertEqual(merged["replaces"], "P01-C-1")
        self.assertEqual(model.lookup(self.s, merged["replaces"])["sources"], ["P01-A-1", "P01-B-1"])
        for expected in ("P01-C-2", "P03-A-2", "P04-A-2"):
            (row,) = self.finish_ready()
            self.assertEqual(row["key"], expected)
            self.select(row["key"])
        self.assertNotEqual(first["directory"], quality.integrate(self.s, self.home)["directory"])

    def test_manifest_rejects_traversal_duplicates_and_changed_source(self):
        self.upstream()
        file = self.artifact("P01-A-1")
        for paths in ([], [file.name, file.name.upper()], ["../result.txt"], [str(file)]):
            with self.assertRaises(SwarmError):
                quality.files(file.parent, paths)
        proxy = file.parent / "other.txt"
        proxy.hardlink_to(file)
        with self.assertRaises(SwarmError):
            quality.files(file.parent, [file.name])
        proxy.unlink()
        (row,) = self.finish_ready()
        file.write_bytes(b"stale")
        with self.assertRaises(SwarmError):
            quality.verify_dependencies(self.s, self.home, row)
        with self.assertRaises(SwarmError):
            self.select(row["key"])

    def test_assembly_resets_acceptance_and_detects_changes(self):
        integration = self.integrated()
        folder = self.home / integration["directory"]
        quality.accept(self.s, self.home, "R1", "old verification")
        with self.assertRaises(SwarmError):
            quality.assembled(self.s, self.home, ["P01/result.txt"], "cannot overwrite")
        final = folder / "_final" / "result.txt"
        final.parent.mkdir()
        final.write_bytes(b"custom result")
        quality.assembled(self.s, self.home, ["_final/result.txt"], "assembled")
        self.assertEqual(self.s["acceptance"], {})
        with self.assertRaises(SwarmError):
            quality.deliver(self.s, self.home, "missing acceptance")
        for req in ("R1", "R2"):
            quality.accept(self.s, self.home, req, "checked")
        self.s["temporary"]["capacity"] = {"restored": False}
        with self.assertRaises(SwarmError):
            quality.deliver(self.s, self.home, "not restored")
        self.s["temporary"]["capacity"]["restored"] = True
        for target in (final, folder / "P01/result.txt", self.artifact("P01-A-1")):
            original = target.read_bytes()
            target.write_bytes(b"another result")
            with self.assertRaises(SwarmError):
                quality.deliver(self.s, self.home, "changed")
            target.write_bytes(original)
        release = quality.deliver(self.s, self.home, "verified")
        self.assertEqual(release, integration)
        self.assertEqual(self.s["phase"], "delivered")
