"""Cross-phase CLI checks with a temporary ledger and synthetic host signals."""

import hashlib
import json
from pathlib import Path
import unittest

import test_runtime
from swarm_it import model
from swarm_it.common import SwarmError


class Transitions(unittest.TestCase):
    def setUp(self):
        self.flow = test_runtime.Workflow()
        self.addCleanup(self.flow.doCleanups)
        self.flow.setUp()
        self.flow.ready()
        self.cmd = self.flow.run_cmd
        self.progress = self.flow.home / "progress.md"

    def revision(self, version):
        plan = json.loads(self.flow.plan.read_bytes())
        plan["version"] = version
        plan["tasks"][0]["variants"].pop()
        plan["tasks"][1]["depends"] = ["P01"]
        path = self.flow.project / "chain.json"
        path.write_text(json.dumps(plan), encoding="utf8")
        return self.cmd("revise", path, "--reason", "strict dependency chain")

    def local(self):
        draft = self.revision("serial")
        self.cmd("confirm", draft["fingerprint"], "--evidence", "approved serial plan")
        (job,) = self.cmd("reserve", "--slots", 1)["dispatch"]
        self.cmd("start", job["key"], "main", "--local")
        return job["key"], Path(job["directory"])

    def hold(self, key, *extra):
        return self.cmd("report", key, "--current", "saved", "--next", "wait", "--hold", *extra)

    def test_held_local_round_requires_recorded_stop_before_revision(self):
        key, folder = self.local()
        (folder / "notes.txt").write_bytes(b"checked")
        self.cmd("config", "threads", "--evidence", "fixture original")
        self.cmd("persistent", "unknown", "--evidence", "signal lost")
        self.hold(key, "--file", "notes.txt")
        before = self.cmd("verify")
        with self.assertRaisesRegex(SwarmError, "stop"):
            self.revision("replacement")
        self.assertEqual(self.cmd("verify"), before)
        self.cmd("stop", key, "--reason", "local work finished without submission")
        draft = self.revision("replacement")
        self.assertFalse(draft["confirmed"])
        with self.assertRaisesRegex(SwarmError, "temporary settings"):
            self.cmd("cancel", "--reason", "withdrawn")
        self.cmd("config", "threads", "--restore", "--evidence", "fixture restored")
        self.cmd("cancel", "--reason", "withdrawn")
        old = model.lookup(self.cmd("status"), key)
        self.assertEqual(old["status"], "superseded")
        self.assertEqual(old["artifacts"][0]["path"], "notes.txt")
        self.assertEqual((folder / "notes.txt").read_bytes(), b"checked")

    def test_second_pause_accepts_host_stop_for_held_native_round(self):
        (job,) = self.flow.dispatch()
        key = job["key"]
        self.cmd("pause", "--reason", "verify inputs")
        self.hold(key)
        self.cmd("resume", "--evidence", "current inputs verified")
        self.cmd("persistent", "off", "--evidence", "signal changed")
        self.hold(key)
        self.flow.fire("SubagentStop", child=key)
        self.assertEqual(self.revision("replacement")["phase"], "draft")
        old = model.lookup(self.cmd("status"), key)
        self.assertTrue(old["host_stopped"])
        self.assertNotIn("interrupted_at", old)

    def test_two_pauses_and_final_submission_retain_prior_checkpoint_hashes(self):
        key, folder = self.local()
        draft = folder / "draft.txt"
        draft.write_bytes(b"first")
        self.cmd("pause", "--reason", "first check")
        self.hold(key, "--file", draft.name, "--done", 1)
        self.cmd("audit", key, "--evidence", "verified first draft")
        self.hold(key, "--file", draft.name)
        self.cmd("resume", "--evidence", "checked first draft")
        self.cmd("persistent", "off", "--evidence", "pause again")
        draft.write_bytes(b"second")
        self.hold(key, "--file", draft.name, "--done", 2)
        self.flow.credentials()
        self.cmd("resume", "--evidence", "verified latest checkpoint")
        (folder / "final.txt").write_bytes(b"result")
        self.cmd("submit", key, "--file", "final.txt", "--evidence", "verified output")
        self.cmd("review", key, "pass", "--evidence", "checked output independently")
        row = model.lookup(self.cmd("status"), key)
        self.assertEqual([f["path"] for f in row["artifacts"]], ["final.txt"])
        self.progress.unlink()
        self.cmd("recover", "--preserve")
        progress = self.progress.read_text("utf8")
        for content in (b"first", b"second"):
            digest = hashlib.sha256(content).hexdigest()
            self.assertEqual(progress.count(digest), 1)
            self.assertTrue(
                any(digest in h["message"] and draft.name in h["message"] for h in row["history"])
            )

    def test_cancel_preserves_reviews_without_asking_for_reassignment(self):
        failed, passed, stopped = self.flow.dispatch(3)
        self.flow.finish(failed)
        self.flow.finish(passed)
        self.cmd("review", failed["key"], "fail", "--evidence", "incorrect count")
        self.cmd("pause", "--reason", "winding down")
        self.cmd("stop", stopped["key"], "--reason", "interruption verified")
        self.cmd("cancel", "--reason", "withdrawn")
        state = self.cmd("status")
        self.assertNotIn("previous_phase", state)
        self.assertEqual(model.lookup(state, failed["key"])["review"], "incorrect count")
        self.assertEqual(model.lookup(state, passed["key"])["status"], "passed")
        self.assertTrue(all("cancel" in row["next"] for row in model.current(state)))
        current = self.progress.read_text("utf8").split("## event history")[0]
        self.assertNotRegex(current, "reassign|Compare candidates")
        (Path(passed["directory"]) / "a.txt").write_bytes(b"later change")
        watch = self.cmd("watch")
        self.assertFalse(watch["ready"])
        self.assertEqual([p["key"] for p in watch["checks"]], [passed["key"]])
        self.assertNotRegex(watch["checks"][0]["action"], "fix|rework|reassign")
