"""Eight-way CLI exercises with simulated host events, real temporary files and a local board."""

import copy
import json
import unittest
from pathlib import Path
from unittest.mock import patch

import bootstrap
import swarm
import test_runtime
from swarm_it import model, participation
from swarm_it.common import SwarmError


class EightFloor(unittest.TestCase):
    def setUp(self):
        self.flow = test_runtime.Workflow()
        self.addCleanup(self.flow.doCleanups)
        self.flow.setUp()
        self.flow.floor_fixture.stop()  # The helper sets up an unconfirmed legacy draft.
        self.assertEqual(participation.MINIMUM, 8)
        self.flow.parser = swarm.parser()
        self.call = self.flow.run_cmd
        example = bootstrap.SCRIPTS.parent / "assets/plan.single.json"
        self.plan = json.loads(example.read_text(encoding="utf8"))
        self.assertEqual(len(self.plan["tasks"]), 1)
        self.assertEqual([v["id"] for v in self.plan["tasks"][0]["variants"]], list("ABCDEFGH"))

    def draft(self, version, count=8):
        task = self.plan["tasks"][0]
        plan = dict(self.plan, version=version, tasks=[dict(task, variants=task["variants"][:count])])
        path = self.flow.project / (version + ".json")
        path.write_text(json.dumps(plan), encoding="utf8")
        self.flow.init = self.call("revise", path, "--reason", "independent fixture routes")
        return path

    def test_reject_seven_and_require_confirmation_of_eight(self):
        self.assertIn("8 distinct native subagents", self.flow.parser.format_help())
        short = self.draft("short", 7)
        old = self.flow.init["fingerprint"]
        with self.assertRaisesRegex(SwarmError, "7 assignments.*8 distinct native subagents.*same task"):
            self.call("validate", short)
        with self.assertRaisesRegex(SwarmError, "8 distinct native subagents"):
            self.call("confirm", old, "--evidence", "too few")
        valid = self.draft("eight")
        self.assertEqual(self.call("validate", valid)["fingerprint"], self.flow.init["fingerprint"])
        with self.assertRaisesRegex(SwarmError, "SHA-256"):
            self.call("confirm", old, "--evidence", "stale")
        self.flow.ready()
        self.assertEqual(self.call("watch")["participation"]["fresh_needed"], 8)

    def test_old_confirmation_and_unused_reservation_cannot_bypass_floor_after_upgrade(self):
        self.draft("legacy", 5)
        with patch.object(participation, "MINIMUM", 5):  # Reproduce an older, confirmed ledger.
            self.flow.ready()
            self.call("reserve", "--slots", 1)
        self.assertEqual(self.call("watch")["ready"], [])
        denied = self.flow.fire("PreToolUse", tool_name="collaboration.spawn_agent")
        self.assertEqual(denied["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertIn("8 distinct native subagents", str(self.call("preflight")["issues"]))
        self.assertEqual(self.call("status")["phase"], "paused")
        self.draft("updated")
        self.flow.ready()
        self.assertEqual(len(self.call("reserve", "--slots", 8)["dispatch"]), 3)

    def test_one_slot_eight_workers_and_no_credit_for_a_reused_identity(self):
        self.draft("single")
        self.call("capacity", 1, "--evidence", "synthetic single slot")
        self.flow.ready()
        for count in range(1, 8):
            (job,) = self.flow.dispatch(8)
            self.flow.finish(job)
            stats = self.call("watch")["participation"]
            self.assertEqual(
                (stats["reviewed"], stats["fresh_needed"], stats["peak"]), (count, 8 - count, 1)
            )
        with self.assertRaisesRegex(SwarmError, "7 distinct native subagents.*8 are required"):
            self.call("integrate")
        (last,) = self.call("reserve", "--slots", 8)["dispatch"]
        key = last["key"]
        previous = job["key"]
        token = self.call("identify", as_child=previous)["subject"]
        before = self.flow.store.read("alpha")
        with self.assertRaisesRegex(SwarmError, "8 distinct native subagents"):
            self.call("start", key, "/root/" + previous, "--subject", token, "--via-message")
        self.assertEqual(self.flow.store.read("alpha"), before)
        self.start_fresh(key)
        self.flow.finish(last)
        stats = self.call("status")["participation"]
        self.assertEqual((stats["distinct"], stats["reviewed"], stats["peak"]), (8, 8, 1))
        self.call("select", key, "--reason", "chosen from eight")
        self.assertEqual(self.call("integrate")["sources"], {"P01": key})

    def test_eight_in_one_batch_duplicate_rollback_and_independent_merge_review(self):
        self.draft("batch")
        self.call("capacity", 8, "--evidence", "synthetic full wave")
        self.flow.ready()
        jobs = self.call("reserve", "--slots", 8)["dispatch"]
        keys = [job["key"] for job in jobs]
        self.assertEqual(len({job["directory"] for job in jobs}), 8)
        for _ in keys:
            self.flow.fire("PreToolUse", tool_name="collaboration.spawn_agent")
        for key in reversed(keys):
            self.flow.fire("SubagentStart", child=key)
        args = []
        for key in keys:
            token = self.call("identify", as_child=key)["subject"]
            if args:
                args.extend(["--also", key, "/root/" + key, token])
            else:
                args.extend([key, "/root/" + key, "--subject", token])
        before = self.flow.store.read("alpha")
        with self.assertRaises(SwarmError):
            self.call("start", *args[:-1], args[3])
        self.assertEqual(self.flow.store.read("alpha"), before)
        self.call("start", *args)
        self.assertEqual(self.call("watch")["participation"]["peak"], 8)
        for job in jobs:
            self.flow.finish(job)
        merge = self.call("merge", *keys, "--variant", "I", "--tool", "editor", "--reason", "combine")
        (editor,) = self.flow.dispatch()
        self.assertEqual([row["key"] for row in editor["sources"]], keys)
        with self.assertRaisesRegex(SwarmError, "review"):
            self.call("select", keys[0], "--reason", "unfinished merge")
        self.flow.finish(editor)
        self.call("select", merge["key"], "--reason", "better than strongest original")
        integrated = self.call("integrate")
        self.assertEqual(integrated["sources"], {"P01": merge["key"]})
        for requirement in self.plan["requirements"]:
            self.call("accept", requirement["id"], "--evidence", "synthetic verification")
        self.call("deliver", "--evidence", "simulated host only")
        self.assertEqual(self.call("status")["phase"], "delivered")
        for job in jobs:
            self.assertEqual((Path(job["directory"]) / "a.txt").read_text(), "verified " + job["key"])

    def test_owner_cannot_turn_a_worker_check_in_into_a_submission(self):
        self.draft("proxy")
        self.flow.ready()
        (job,) = self.flow.dispatch()
        key = job["key"]
        self.call("report", key, "--done", 0, "--current", "start", "--next", "build", as_child=key)
        self.flow.fire("SubagentStop", child=key)
        self.assertFalse(list(Path(job["directory"]).iterdir()))
        (Path(job["directory"]) / "a.txt").write_text("owner only")
        self.call("report", key, "--done", len(job["checks"]), "--current", "done", "--next", "submit")
        before = self.flow.store.read("alpha")
        with self.assertRaisesRegex(SwarmError, "submit its own work"):
            self.call("submit", key, "--file", "a.txt", "--evidence", "owner supplied a file")
        self.assertEqual(self.flow.store.read("alpha"), before)
        self.call("stop", key, "--reason", "worker stopped without submitting")
        self.call("retry", key, "--reason", "new worker required")
        self.assertEqual(self.call("status")["participation"]["reviewed"], 0)

    def test_author_can_merge_but_cannot_return_to_an_independent_retry(self):
        self.draft("routeOrder")
        self.call("capacity", 8, "--evidence", "synthetic full wave")
        self.flow.ready()
        jobs = self.flow.dispatch(8)
        for job in jobs:
            self.flow.finish(job)
        a, b, c = [job["key"] for job in jobs[:3]]
        # The merge row is created first, but the replacement for B starts first.
        self.call("merge", a, c, "--variant", "M", "--tool", "editor", "--reason", "combine")
        self.call("review", b, "fail", "--evidence", "failed a later check")
        author = self.call("retry", b, "--reason", "rewrite B")["key"]
        editor, replacement = self.call("reserve", "--slots", 2)["dispatch"]
        self.assertEqual(replacement["key"], author)
        self.start_fresh(author)
        self.flow.finish(replacement)
        token = self.call("identify", as_child=author)["subject"]
        reuse = ("/root/" + author, "--subject", token, "--via-message")
        key = editor["key"]
        self.call("start", key, *reuse)
        visible = {r["key"] for r in self.call("status", as_child=author)["rows"]}
        self.assertEqual(visible, {a, c, key})
        originals = [(Path(src["directory"]) / "a.txt").read_text() for src in editor["sources"]]
        (Path(editor["directory"]) / "a.txt").write_text(" ".join(originals))
        self.call("report", key, "--done", 1, "--current", "merged", "--next", "submit", as_child=author)
        self.call("submit", key, "--file", "a.txt", "--evidence", "combined A and C", as_child=author)
        self.flow.fire("SubagentStop", child=author)
        self.call("review", key, "pass", "--evidence", "compared with both inputs")
        self.call("review", a, "fail", "--evidence", "source invalidated after merge")
        self.call("review", author, "fail", "--evidence", "B needs another retry")
        retry = self.call("retry", author, "--reason", "independent B")["key"]
        (last,) = self.call("reserve", "--slots", 1)["dispatch"]
        self.assertEqual(last["key"], retry)
        before = self.flow.store.read("alpha")
        with self.assertRaisesRegex(SwarmError, "merge"):
            self.call("start", retry, *reuse)
        self.assertEqual(self.flow.store.read("alpha"), before)
        # Legacy registrations may use a reserved display name. The native
        # subject still had access to A and C, even after another rename.
        for name in ("main", "/root", "/root/renamed"):
            with self.subTest(name=name):
                legacy = copy.deepcopy(before)
                prior = model.lookup(legacy, key)
                prior["agent"] = name
                model.start(legacy, retry, "/root/returning", prior["subject"])
                with self.assertRaisesRegex(SwarmError, "merge"):
                    participation.check_start(legacy)
        self.start_fresh(retry)
        self.flow.finish(last)
        self.call("select", retry, "--reason", "strongest independent solution")
        self.assertEqual(self.call("integrate")["sources"], {"P01": retry})

    def start_fresh(self, key):
        self.flow.fire("PreToolUse", tool_name="collaboration.spawn_agent")
        self.flow.fire("SubagentStart", child=key)
        self.call("start", key, "/root/" + key, "--subject", self.call("identify", as_child=key)["subject"])
